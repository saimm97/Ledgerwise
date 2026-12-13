import datetime
import logging

from django.contrib.auth import get_user_model

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    ListView,
    UpdateView,
)

from Ledgerwise.mixins import (
    FINANCE_MANAGER_PERM,
    SecureViewMixin,
    user_manages_project,
)
from operations.models import Project
from workforce.models import EmployeeProfile, LeaveRequest, LeaveStatus, PayrollItem, PayrollRun, PayrollRunStatus, Timesheet
from workforce import leave as leave_rules
from workforce.services import generate_payroll

from Ledgerwise.exports import FORMATS, ExportMixin, col, export_response, serial_col, requested_format
from Ledgerwise.filtering import filter_bar

from .filters import filter_leave, filter_payroll_runs, filter_payslips, filter_timesheets
from .forms import LeaveRequestForm, TimesheetForm

logger = logging.getLogger(__name__)


def _who(user):
    return (user.get_full_name() or user.email) if user else ""


def _employee_cols():
    return [col("Employee", lambda r: _who(r.employee.user)), col("Designation", "employee.job_title")]


def payslip_columns(with_employee):
    return ([serial_col(), col("Payslip no", "slip_no")] + (_employee_cols() if with_employee else []) + [
        col("Period start", "payroll_run.period_start", "date"), col("Period end", "payroll_run.period_end", "date"),
        col("Designation (at payroll)", "job_title"), col("Pay basis", "salary_type"), col("Hours", "hours_worked", "number"),
        col("Gross pay", "gross_pay", "money"), col("Deductions", "deductions", "money"), col("Net pay", "net_pay", "money"),
    ])


def leave_columns(with_employee):
    return [serial_col()] + (_employee_cols() if with_employee else []) + [
        col("Leave type", "leave_type.name"), col("From", "start_date", "date"), col("To", "end_date", "date"),
        col("Days", "days", "number"), col("Half day", "half_day", "bool"), col("Status", "get_status_display"),
        col("Reason", "reason"), col("Decided by", lambda r: _who(r.decided_by)), col("Decided on", "decided_at", "date"),
    ]


def timesheet_columns(with_employee):
    return [serial_col(), col("Date", "date", "date")] + (_employee_cols() if with_employee else []) + [
        col("Project", "project.name"), col("Hours", "hours_worked", "number"), col("Status", "get_status_display"),
        col("Payment", "get_payed_status_display"), col("Approved by", lambda t: _who(t.approved_by)), col("Approved on", "approved_at", "date"),
    ]


def _warn(request, filters):
    for problem in filters.errors:
        messages.warning(request, problem)


def _options(queryset, label=str):
    return [(obj.pk, label(obj)) for obj in queryset]


def _person(profile):
    return profile.user.get_full_name() or profile.user.email



PAYSLIP_BAR = [
    {"name": "q", "label": "Search", "kind": "search", "placeholder": "Payslip no or designation", "wide": True},
    {"name": "date_from", "label": "Period from", "kind": "date"},
    {"name": "date_to", "label": "Period to", "kind": "date"},
    {"name": "salary_type", "label": "Pay basis", "kind": "select", "empty": "Any", "options": [("fixed", "Fixed salary"), ("hourly", "Hourly")], "advanced": True},
    {"name": "net_min", "label": "Net from", "kind": "number", "advanced": True},
    {"name": "net_max", "label": "Net to", "kind": "number", "advanced": True},
    {"name": "sort", "label": "Sort by", "kind": "select", "empty": "Newest first", "options": [("oldest", "Oldest first"), ("net_high", "Highest net")], "advanced": True},
]

TIMESHEET_STATUS = [("submitted", "Submitted"), ("approved", "Approved")]
PAID_STATUS = [("unpaid", "Unpaid"), ("paid", "Paid")]
TIMESHEET_SORTS = [("newest", "Newest first"), ("oldest", "Oldest first"), ("hours", "Most hours")]


class MyTimesheetListView(ExportMixin, LoginRequiredMixin, ListView):
    export_title = "My timesheets"
    export_name = "my-timesheets"

    def get_export_columns(self):
        return timesheet_columns(False)

    model = Timesheet
    template_name = "workforce/timesheet/my_list.html"
    context_object_name = "timesheets"

    def get_queryset(self):
        base = Timesheet.objects.filter(employee__user=self.request.user).select_related("project")
        queryset, filters = filter_timesheets(base, self.request.GET)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        projects = Project.objects.filter(timesheets__employee__user=self.request.user).distinct().order_by("name")
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "project", "label": "Project", "kind": "select", "empty": "All projects", "options": _options(projects, lambda p: p.name)},
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": TIMESHEET_STATUS},
            {"name": "paid", "label": "Payment", "kind": "select", "empty": "Any", "options": PAID_STATUS},
            {"name": "date_from", "label": "Date from", "kind": "date", "advanced": True},
            {"name": "date_to", "label": "Date to", "kind": "date", "advanced": True},
            {"name": "hours_min", "label": "Hours from", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "hours_max", "label": "Hours to", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "sort", "label": "Sort by", "kind": "select", "empty": "Newest first", "options": TIMESHEET_SORTS[1:], "advanced": True},
        ])
        return context


class TimesheetCreateView(SecureViewMixin, CreateView):
    model = Timesheet
    form_class = TimesheetForm
    template_name = "workforce/timesheet/form.html"
    success_url = reverse_lazy("my_timesheets")
    require_profile = True

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.employee = self.profile
        form.instance.status = "submitted"

        try:
            return super().form_valid(form)
        except ValidationError as e:
            form.add_error(None, e)
            shown_errors = set()
            for msg in form.non_field_errors():
                if msg not in shown_errors:
                    messages.error(self.request, msg)
                    shown_errors.add(msg)
            return self.form_invalid(form)

    def form_invalid(self, form):
        shown_errors = set()
        for field in form:
            for error in field.errors:
                if error not in shown_errors:
                    messages.error(self.request, f"{field.label}: {error}")
                    shown_errors.add(error)
        return super().form_invalid(form)


class OwnSubmittedTimesheetMixin(LoginRequiredMixin):
    """Edit or delete only your own timesheets, and only while they are still "submitted".

    Anything else answers 404, so nobody can probe for other people's timesheet ids.
    """
    model = Timesheet
    success_url = reverse_lazy("my_timesheets")

    def get_queryset(self):
        return Timesheet.objects.filter(employee__user=self.request.user, status="submitted")


class TimesheetUpdateView(OwnSubmittedTimesheetMixin, UpdateView):
    form_class = TimesheetForm
    template_name = "workforce/timesheet/form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs


class TimesheetDeleteView(OwnSubmittedTimesheetMixin, DeleteView):
    template_name = "workforce/timesheet/confirm_delete.html"


class ProjectTimesheetListView(ExportMixin, SecureViewMixin, ListView):
    export_title = "Project timesheets"
    export_name = "project-timesheets"

    def get_export_columns(self):
        return timesheet_columns(True)

    """Timesheets on the projects the signed-in user manages."""
    model = Timesheet
    template_name = "workforce/timesheet/project_list.html"
    context_object_name = "timesheets"

    def get_queryset(self):
        base = Timesheet.objects.filter(
            project__company=self.request.user.company_id,
            project__project_manager__user=self.request.user,
        ).select_related("employee__user", "project")
        queryset, filters = filter_timesheets(base, self.request.GET, with_employee=True)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        projects = Project.objects.filter(company=user.company_id, project_manager__user=user).order_by("name")
        people = (EmployeeProfile.objects.filter(timesheets__project__in=projects).distinct()
                  .select_related("user").order_by("user__first_name", "user__email"))
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "project", "label": "Project", "kind": "select", "empty": "All projects", "options": _options(projects, lambda p: p.name)},
            {"name": "employee", "label": "Employee", "kind": "select", "empty": "Anyone", "options": _options(people, _person)},
            {"name": "approver", "label": "Approved by", "kind": "select", "empty": "Anyone", "advanced": True,
             "options": [(u.pk, u.get_full_name() or u.email) for u in get_user_model().objects.filter(company_id=user.company_id, approved_timesheets__isnull=False).distinct()]},
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": TIMESHEET_STATUS},
            {"name": "paid", "label": "Payment", "kind": "select", "empty": "Any", "options": PAID_STATUS},
            {"name": "date_from", "label": "Date from", "kind": "date", "advanced": True},
            {"name": "date_to", "label": "Date to", "kind": "date", "advanced": True},
            {"name": "hours_min", "label": "Hours from", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "hours_max", "label": "Hours to", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "sort", "label": "Sort by", "kind": "select", "empty": "Newest first", "options": TIMESHEET_SORTS[1:], "advanced": True},
        ])
        return context


class TimesheetApproveView(SecureViewMixin, View):
    """Approve a submitted timesheet: the project's manager only, never your own, only once."""

    def post(self, request, pk, *args, **kwargs):
        timesheet = get_object_or_404(
            Timesheet.objects.select_related("project", "employee__user"),
            pk=pk,
            project__company=request.user.company_id,
        )
        if not user_manages_project(request.user, timesheet.project):
            raise PermissionDenied("You are not the manager of this project.")
        if timesheet.employee.user_id == request.user.id:
            raise PermissionDenied("You cannot approve your own timesheet.")

        with transaction.atomic():
            locked = Timesheet.objects.select_for_update().get(pk=timesheet.pk)
            if locked.status != "submitted":
                messages.error(request, "This timesheet has already been approved.")
                return redirect("project_timesheets")
            locked.status = "approved"
            locked.approved_by = request.user
            locked.approved_at = timezone.now()
            locked.save()

        messages.success(request, "Timesheet approved.")
        return redirect("project_timesheets")


def _can_manage_payroll(user):
    return user.is_authenticated and user.has_perm(FINANCE_MANAGER_PERM)


def _ytd(items):
    """Totals for a list or queryset of PayrollItem."""
    from django.db.models import Sum
    agg = items.aggregate(gross=Sum("gross_pay"), deductions=Sum("deductions"), net=Sum("net_pay"))
    return {k: (v or 0) for k, v in agg.items()}


class MyPayrollView(ExportMixin, LoginRequiredMixin, ListView):
    export_title = "My payslips"
    export_name = "my-payslips"

    def get_export_columns(self):
        return payslip_columns(False)

    """The signed-in person's payslip history, newest first, with year-to-date totals."""
    model = PayrollItem
    template_name = "payroll/my_payroll.html"
    context_object_name = "payroll_items"

    def get_queryset(self):
        profile = getattr(self.request.user, "employee_profile", None)
        if profile is None:
            # Users without an employee profile (for example a fresh superuser) have no payslips yet.
            return PayrollItem.objects.none()
        queryset, filters = filter_payslips(PayrollItem.objects.filter(employee=profile).select_related("payroll_run"), self.request.GET)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        from django.utils import timezone as dj_tz
        context = super().get_context_data(**kwargs)
        qs = self.object_list
        context["lifetime"] = _ytd(qs)
        context["this_year"] = _ytd(qs.filter(payroll_run__period_start__year=dj_tz.localdate().year))
        context["year"] = dj_tz.localdate().year
        context["filter_bar"] = filter_bar(self.request.GET, PAYSLIP_BAR)
        return context


class PayrollManagerMixin(SecureViewMixin):
    """Only people who may run payroll, and only for their own company."""
    required_perm = FINANCE_MANAGER_PERM


def _payslip_context(item):
    """Everything a payslip page or PDF needs, taken from the stored snapshot plus the timesheets in the period."""
    from django.db.models import Sum
    run = item.payroll_run
    by_project = (Timesheet.objects.filter(employee=item.employee, date__gte=run.period_start, date__lte=run.period_end,
                                           status="approved")
                  .values("project__name").annotate(hours=Sum("hours_worked")).order_by("project__name"))
    earlier = PayrollItem.objects.filter(employee=item.employee, payroll_run__period_start__year=run.period_start.year,
                                         payroll_run__period_start__lte=run.period_start)
    return {"item": item, "run": run, "employee": item.employee, "person": item.employee.user,
            "company": run.company, "by_project": by_project, "ytd": _ytd(earlier)}


def _get_payslip(request, pk):
    item = get_object_or_404(PayrollItem.objects.select_related("payroll_run__company", "employee__user"), pk=pk)
    own = getattr(request.user, "employee_profile", None)
    is_own = own is not None and own.pk == item.employee_id
    is_manager = _can_manage_payroll(request.user) and request.user.company_id == item.payroll_run.company_id
    if not (is_own or is_manager):
        raise PermissionDenied
    return item


class PayslipView(LoginRequiredMixin, View):
    def get(self, request, pk):
        from django.shortcuts import render
        return render(request, "payroll/payslip.html", _payslip_context(_get_payslip(request, pk)))


class PayslipPDFView(LoginRequiredMixin, View):
    def get(self, request, pk):
        from django.http import HttpResponse
        from django.template.loader import render_to_string
        from weasyprint import HTML
        item = _get_payslip(request, pk)
        html = render_to_string("payroll/payslip_pdf.html", _payslip_context(item))
        response = HttpResponse(HTML(string=html).write_pdf(), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="Payslip-{item.slip_no or item.pk}.pdf"'
        return response


class EmployeePayrollHistoryView(ExportMixin, LoginRequiredMixin, ListView):
    export_title = "Pay history"
    export_name = "pay-history"

    def get_export_columns(self):
        return payslip_columns(False)

    """Every payslip ever issued to one employee (payroll managers, or the employee themself)."""
    template_name = "payroll/employee_history.html"
    context_object_name = "payroll_items"

    def get_employee(self):
        emp = get_object_or_404(EmployeeProfile.objects.select_related("user"), pk=self.kwargs["pk"])
        own = getattr(self.request.user, "employee_profile", None)
        if not ((own is not None and own.pk == emp.pk)
                or (_can_manage_payroll(self.request.user) and self.request.user.company_id == emp.company_id)):
            raise PermissionDenied
        return emp

    def get_queryset(self):
        self.employee = self.get_employee()
        queryset, filters = filter_payslips(PayrollItem.objects.filter(employee=self.employee).select_related("payroll_run"), self.request.GET)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(employee=self.employee, lifetime=_ytd(self.object_list), filter_bar=filter_bar(self.request.GET, PAYSLIP_BAR))
        return context


class PayrollRunDetailView(PayrollManagerMixin, DetailView):
    """One payroll run with every person's complete pay line."""
    model = PayrollRun
    template_name = "payroll/payroll_run_detail.html"
    context_object_name = "run"

    def get_queryset(self):
        return PayrollRun.objects.filter(company=self.request.user.company_id)

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if fmt:
            run = self.get_object()
            items = run.items.select_related("employee__user", "payroll_run").order_by("employee__user__first_name", "employee__user__email")
            period = f"{run.period_start:%d %b %Y} to {run.period_end:%d %b %Y}"
            return export_response(fmt, title=f"Payroll {period}", name=f"payroll-{run.period_start:%Y-%m}", params=request.GET,
                                   rows=items, columns=payslip_columns(True))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        items = self.object.items.select_related("employee__user").order_by("employee__user__first_name", "employee__user__email")
        context["items"] = items
        context["totals"] = _ytd(items)
        context["total_hours"] = sum(i.hours_worked for i in items)
        return context


class PayrollRunCreateView(PayrollManagerMixin, CreateView):
    model = PayrollRun
    fields = ("period_start", "period_end")
    template_name = "payroll/payroll_run_form.html"

    def form_valid(self, form):
        form.instance.company = self.company
        form.instance.created_by = self.request.user
        try:
            # One transaction: a failure must not leave a half-made run behind.
            with transaction.atomic():
                # Lock the company row, so two runs started together are handled one after the other
                # and the overlap check sees the first one.
                self.company.__class__.objects.select_for_update().get(pk=self.company.pk)
                response = super().form_valid(form)
                generate_payroll(form.instance)
        except ValidationError as e:
            form.add_error(None, e)
            return self.form_invalid(form)
        except Exception:
            logger.exception("Payroll generation failed for company %s", self.company.pk)
            messages.error(self.request, "Payroll could not be generated. Nothing was saved. Please try again or contact support.")
            return self.form_invalid(form)
        messages.success(self.request, "Payroll generated successfully!")
        return response

    def get_success_url(self):
        return reverse_lazy("payroll_list")


class PayrollRunListView(ExportMixin, PayrollManagerMixin, ListView):
    export_title = "Payroll runs"
    export_name = "payroll-runs"
    export_columns = [
        serial_col(), col("Period start", "period_start", "date"), col("Period end", "period_end", "date"), col("Status", "get_status_display"),
        col("People", "people", "number"), col("Gross", "gross", "money"), col("Deductions", "deducted", "money"), col("Net", "net", "money"),
        col("Created by", lambda r: _who(r.created_by)), col("Processed on", "processed_at", "date"),
    ]

    model = PayrollRun
    template_name = "payroll/payroll_list.html"
    context_object_name = "payroll_runs"

    def get_queryset(self):
        from django.db.models import Count, Sum
        base = (PayrollRun.objects.filter(company=self.request.user.company_id)
                .select_related("created_by")
                .annotate(people=Count("items"), gross=Sum("items__gross_pay"),
                          deducted=Sum("items__deductions"), net=Sum("items__net_pay")))
        queryset, filters = filter_payroll_runs(base, self.request.GET)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": PayrollRunStatus.choices},
            {"name": "date_from", "label": "Period from", "kind": "date"},
            {"name": "date_to", "label": "Period to", "kind": "date"},
            {"name": "created_by", "label": "Created by", "kind": "select", "empty": "Anyone", "advanced": True,
             "options": [(u.pk, u.get_full_name() or u.email) for u in get_user_model().objects.filter(company_id=self.request.user.company_id, created_payroll_runs__isnull=False).distinct()]},
            {"name": "processed_from", "label": "Processed from", "kind": "date", "advanced": True},
            {"name": "processed_to", "label": "Processed to", "kind": "date", "advanced": True},
            {"name": "sort", "label": "Sort by", "kind": "select", "empty": "Newest first", "options": [("oldest", "Oldest first")]},
        ])
        return context


class MyLeaveView(ExportMixin, SecureViewMixin, ListView):
    export_title = "My leave requests"
    export_name = "my-leave"

    def get_export_columns(self):
        return leave_columns(False)

    """Own leave balances for this year and own requests."""
    template_name = "workforce/leave/my_leave.html"
    context_object_name = "requests"
    require_profile = True

    def get_queryset(self):
        base = LeaveRequest.objects.filter(employee=self.profile).select_related("leave_type")
        queryset, filters = filter_leave(base, self.request.GET)
        _warn(self.request, filters)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        leave_rules.ensure_default_leave_types(self.company)
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": LeaveStatus.choices},
            {"name": "type", "label": "Leave type", "kind": "select", "empty": "All types",
             "options": _options(self.company.leave_types.filter(is_active=True), lambda t: t.name)},
            {"name": "date_from", "label": "From", "kind": "date"},
            {"name": "date_to", "label": "To", "kind": "date"},
            {"name": "days_min", "label": "Days from", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "days_max", "label": "Days to", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "half_day", "label": "Half day", "kind": "select", "empty": "Any", "options": [("yes", "Half days only"), ("no", "Full days only")], "advanced": True},
            {"name": "decided_by", "label": "Decided by", "kind": "select", "empty": "Anyone", "advanced": True,
             "options": [(u.pk, u.get_full_name() or u.email) for u in get_user_model().objects.filter(decided_leaves__isnull=False, company_id=self.request.user.company_id).distinct()]},
            {"name": "requested_from", "label": "Requested from", "kind": "date", "advanced": True},
            {"name": "requested_to", "label": "Requested to", "kind": "date", "advanced": True},
        ])
        year = timezone.localdate().year
        context["year"] = year
        context["balances"] = [
            leave_rules.balance(self.profile, t, year)
            for t in self.company.leave_types.filter(is_active=True)
        ]
        return context


class LeaveRequestCreateView(SecureViewMixin, CreateView):
    model = LeaveRequest
    form_class = LeaveRequestForm
    template_name = "workforce/leave/form.html"
    success_url = reverse_lazy("my_leave")
    require_profile = True

    def get_form_kwargs(self):
        leave_rules.ensure_default_leave_types(self.company)
        kwargs = super().get_form_kwargs()
        kwargs["profile"] = self.profile
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Leave request sent for approval.")
        return response


class LeaveCancelView(SecureViewMixin, View):
    require_profile = True

    def post(self, request, pk, *args, **kwargs):
        leave = get_object_or_404(LeaveRequest, pk=pk, employee=self.profile)
        try:
            leave_rules.cancel(leave, request.user)
            messages.success(request, "Leave request cancelled.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("my_leave")


class LeaveApprovalListView(ExportMixin, SecureViewMixin, ListView):
    export_title = "Leave awaiting approval"
    export_name = "leave-approvals"

    def get_export_columns(self):
        return leave_columns(True)

    """Pending leave the signed-in user may decide, plus recent decisions."""
    template_name = "workforce/leave/approvals.html"
    context_object_name = "pending"

    def get_queryset(self):
        pending = (LeaveRequest.objects.filter(employee__company=self.request.user.company_id,
                                               status=LeaveStatus.PENDING)
                   .select_related("employee__user", "leave_type").order_by("start_date"))
        pending, filters = filter_leave(pending, self.request.GET, with_employee=True)
        _warn(self.request, filters)
        return [r for r in pending if leave_rules.can_decide(self.request.user, r)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "q", "label": "Search", "kind": "search", "placeholder": "Employee name, email or reason", "wide": True},
            {"name": "type", "label": "Leave type", "kind": "select", "empty": "All types",
             "options": _options(self.request.user.company.leave_types.filter(is_active=True), lambda t: t.name)},
            {"name": "date_from", "label": "From", "kind": "date"},
            {"name": "date_to", "label": "To", "kind": "date"},
            {"name": "days_min", "label": "Days from", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "days_max", "label": "Days to", "kind": "number", "advanced": True, "placeholder": "0"},
            {"name": "half_day", "label": "Half day", "kind": "select", "empty": "Any", "options": [("yes", "Half days only"), ("no", "Full days only")], "advanced": True},
            {"name": "decided_by", "label": "Decided by", "kind": "select", "empty": "Anyone", "advanced": True,
             "options": [(u.pk, u.get_full_name() or u.email) for u in get_user_model().objects.filter(decided_leaves__isnull=False, company_id=self.request.user.company_id).distinct()]},
            {"name": "requested_from", "label": "Requested from", "kind": "date", "advanced": True},
            {"name": "requested_to", "label": "Requested to", "kind": "date", "advanced": True},
        ])
        return context


class LeaveDecideView(SecureViewMixin, View):
    def post(self, request, pk, *args, **kwargs):
        get_object_or_404(LeaveRequest, pk=pk, employee__company=request.user.company_id)
        approve = request.POST.get("decision") == "approve"
        try:
            leave_rules.decide(pk, request.user, approve, request.POST.get("note", ""))
            messages.success(request, "Leave approved." if approve else "Leave rejected.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("leave_approvals")


class EmployeeDetailView(SecureViewMixin, DetailView):
    """One employee's page, opened from the dashboard's employee list.

    Everyone in the company may see the basic card (name, title, role, joined, projects). More is shown
    only to people who need it:
      * "full"    - the employee themself, finance, HR and project administrators: leave, hours, timesheets;
      * "manager" - the manager of a project the employee works on: hours and timesheets, no pay;
      * salary and pay details only for the employee themself and finance.
    Another company's employee answers 404."""
    model = EmployeeProfile
    template_name = "workforce/employee_detail.html"
    context_object_name = "employee"

    def get_queryset(self):
        return (EmployeeProfile.objects.filter(company=self.request.user.company_id)
                .select_related("user", "role", "company"))

    def get_context_data(self, **kwargs):
        from django.db.models import Sum
        from Ledgerwise import analytics
        from Ledgerwise.mixins import (ASSIGN_EMPLOYEES_PERM, MANAGE_PROJECT_PERM, VIEW_ALL_PROJECTS_PERM,
                                       visible_projects)
        context = super().get_context_data(**kwargs)
        emp, user = self.object, self.request.user
        own = self.profile is not None and self.profile.pk == emp.pk
        finance = user.has_perm(FINANCE_MANAGER_PERM)
        hr = any(user.has_perm(p) for p in (ASSIGN_EMPLOYEES_PERM, VIEW_ALL_PROJECTS_PERM, MANAGE_PROJECT_PERM))
        manages = (self.profile is not None
                   and emp.project_assignments.filter(project__project_manager=self.profile).exists())
        full = own or finance or hr
        context.update(
            can_see_work=full or manages,
            can_see_leave=full or manages,
            can_see_pay=own or finance,
            can_edit=user.has_perm("workforce.change_employeeprofile"),
            can_delete=user.has_perm("workforce.delete_employeeprofile"),
            is_own=own,
        )
        visible_ids = set(visible_projects(user).values_list("pk", flat=True))
        context["assignments"] = list(emp.project_assignments.select_related("project").order_by("project__name"))
        context["visible_project_ids"] = visible_ids
        if context["can_see_work"]:
            today = timezone.localdate()
            since = today - datetime.timedelta(days=30)
            context["hours_30d"] = (Timesheet.objects.filter(employee=emp, date__gte=since)
                                    .aggregate(t=Sum("hours_worked"))["t"] or 0)
            context["recent_timesheets"] = (Timesheet.objects.filter(employee=emp)
                                            .select_related("project").order_by("-date")[:10])
            weekly = analytics.weekly_hours(emp)
            context["chart_specs"] = [{"id": "chart-emp-hours", "type": "bar", "labels": weekly["labels"], "unit": "h",
                                       "datasets": [{"label": "Hours", "data": weekly["hours"], "color": "--chart-3"}]}]
        if context["can_see_leave"]:
            leave_rules.ensure_default_leave_types(emp.company)
            year = timezone.localdate().year
            context["leave_year"] = year
            context["balances"] = [leave_rules.balance(emp, t, year) for t in emp.company.leave_types.filter(is_active=True)]
        if context["can_see_pay"]:
            context["allowances"] = emp.allowances.filter(is_active=True)
            context["recoveries"] = emp.recoveries.filter(is_active=True)
        return context
