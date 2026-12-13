from datetime import date, datetime
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import TemplateView
from django.views.generic import CreateView, DetailView

from finance.models import Expense
from Ledgerwise.mixins import (
    SecureViewMixin,
    ASSIGN_EMPLOYEES_PERM,
    user_can_assign,
    user_manages_project,
    user_sees_project_finances,
    visible_projects,
)

from Ledgerwise.exports import FORMATS, col, export_response, id_col, requested_format
from .forms import AssignmentForm, EmployeeProjectForm, ProjectWithClientForm
from .models import Client, Company, EmployeeProject, Project


class CompanyProjectListView(SecureViewMixin, DetailView):
    """The signed-in user's own company only; another company's id answers 404."""
    model = Company
    template_name = "operations/company_projects.html"
    context_object_name = "company"

    def get_queryset(self):
        return Company.objects.filter(pk=self.request.user.company_id)

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if not fmt:
            return super().get(request, *args, **kwargs)
        self.object = self.get_object()
        from .filters import filter_projects
        rows, filters = filter_projects(visible_projects(request.user), request.GET)
        for problem in filters.errors:
            messages.warning(request, problem)
        rows = rows.select_related("project_manager__user", "client").prefetch_related("employee_assignments")
        who = lambda p: p.project_manager.user.get_full_name() or p.project_manager.user.email if p.project_manager else ""  # noqa: E731
        return export_response(fmt, title=f"{self.object.name} projects", name="projects", params=request.GET, rows=rows, columns=[
            id_col(), col("Project", "name"), col("Client", "client.name"), col("Status", "get_status_display"),
            col("Project manager", who), col("Budget", "budget", "money"), col("Start date", "start_date", "date"),
            col("End date", "end_date", "date"), col("People assigned", lambda p: len(p.employee_assignments.all()), "number"),
            col("Registered", "created_at", "date")])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        user = self.request.user
        from Ledgerwise.filtering import active_count, query_string
        from workforce.models import EmployeeProfile
        from .filters import SORTS, STATUSES, filter_projects
        filtered, filters = filter_projects(visible_projects(user), self.request.GET)
        projects = list(
            filtered.select_related("project_manager__user", "client")
            .prefetch_related("employee_assignments__employee")
        )
        for problem in filters.errors:
            messages.warning(self.request, problem)
        context.update(
            filter_values=self.request.GET, filters_active=active_count(self.request.GET), statuses=STATUSES,
            sorts=[(k, v[1]) for k, v in SORTS.items()], result_count=len(projects), query_string=query_string(self.request.GET),
            managers=EmployeeProfile.objects.filter(company=self.company, managed_projects__isnull=False).distinct().select_related("user"),
            clients=Client.objects.filter(company=self.company).order_by("name"),
        )
        context["projects"] = projects
        # Projects whose invoices and payments this user may open (drives the "Monthly view" link).
        context["finance_project_ids"] = {p.id for p in projects if user_sees_project_finances(user, p)}
        return context


class ProjectDetailView(SecureViewMixin, DetailView):
    model = Project
    template_name = "operations/project_detail.html"
    context_object_name = "project"

    def get_queryset(self):
        return visible_projects(self.request.user).select_related(
            "company", "project_manager__user", "client"
        )

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if not fmt:
            return super().get(request, *args, **kwargs)
        self.object = self.get_object()
        context = self.get_context_data(object=self.object)
        who = lambda a: a.employee.user.get_full_name() or a.employee.user.email  # noqa: E731
        rows = [{"a": a, "hours": hours, "approved": approved} for a, hours, approved in context["assignments"]]
        return export_response(fmt, title=f"{self.object.name}: team", name=f"team-{self.object.name}", params=request.GET, rows=rows, columns=[
            col("ID", lambda r: r["a"].pk, "id"), col("Employee", lambda r: who(r["a"])), col("Designation", lambda r: r["a"].employee.job_title),
            col("Role in project", lambda r: r["a"].role_in_project), col("Hours logged", lambda r: r["hours"], "number"),
            col("Approved hours", lambda r: r["approved"], "number")])

    def get_context_data(self, **kwargs):
        from workforce.models import Timesheet

        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        project = self.object
        user = self.request.user

        from Ledgerwise import analytics
        registered = timezone.localtime(project.created_at).date()
        period = analytics.resolve_period(self.request.GET, earliest=registered, default="all")
        for problem in period.errors:
            messages.warning(self.request, problem)
        context["period"] = period
        context["period_form"] = analytics.filter_values(period, self.request.GET)
        context["period_presets"] = [("all", "Since registered")] + list(analytics.PRESETS)
        context["registered"] = registered

        total_approved_expenses = (
            Expense.objects.filter(project=project, status="approved").aggregate(total=Sum("amount"))["total"] or 0
        )
        context["period_expenses"] = (
            Expense.objects.filter(project=project, status="approved", expense_date__gte=period.start,
                                   expense_date__lte=period.end).aggregate(total=Sum("amount"))["total"] or 0
        )
        context["total_approved_expenses"] = total_approved_expenses
        if project.budget:
            context["profit_loss_percentage"] = round(
                ((project.budget - total_approved_expenses) / project.budget) * 100, 2
            )
        else:
            context["profit_loss_percentage"] = 0

        # Hours logged on this project by each assigned person (one query)
        logged = {
            row["employee_id"]: row
            for row in Timesheet.objects.filter(project=project, date__gte=period.start, date__lte=period.end)
            .values("employee_id").annotate(
                total=Sum("hours_worked"), approved=Sum("hours_worked", filter=Q(status="approved"))
            )
        }
        context["assignments"] = [
            (a, (logged.get(a.employee_id) or {}).get("total") or 0, (logged.get(a.employee_id) or {}).get("approved") or 0)
            for a in project.employee_assignments.select_related("employee__user")
        ]
        context["total_hours"] = sum((row["total"] or 0) for row in logged.values())

        context["can_manage"] = user_manages_project(user, project)
        context["can_see_finances"] = user_sees_project_finances(user, project)
        from Ledgerwise import analytics
        context["hours_chart"] = analytics.hours_by_month(Timesheet.objects.filter(project=project), period=period)
        if context["can_see_finances"]:
            context["spend_chart"] = analytics.project_spend(project, period=period)
            context["category_chart"] = analytics.expense_by_category(Expense.objects.filter(project=project), period=period)
        h = context["hours_chart"]
        specs = [{"id": "chart-proj-hours", "type": "bar", "labels": h["labels"], "unit": "h",
                  "datasets": [{"label": "Hours", "data": h["hours"], "color": "--chart-3"}]}]
        if context["can_see_finances"]:
            sp, ca = context["spend_chart"], context["category_chart"]
            specs += [
                {"id": "chart-proj-spend", "type": "line", "labels": sp["labels"], "datasets": [
                    {"label": "Cumulative spend", "data": sp["spent"], "color": "--chart-1", "fill": True},
                    {"label": "Budget", "data": sp["budget"], "color": "--chart-4", "dash": True}]},
                {"id": "chart-proj-cats", "type": "doughnut", "labels": ca["labels"], "datasets": [{"data": ca["values"]}]},
            ]
        context["chart_specs"] = specs
        context["can_assign"] = user_can_assign(user, project)
        context["can_edit"] = user.has_perm("operations.change_project")
        context["can_delete"] = user.has_perm("operations.delete_project")
        if context["can_assign"]:
            context.setdefault("employee_project_form", EmployeeProjectForm(company=project.company))
        return context

    def post(self, request, *args, **kwargs):
        """Assign an employee. The project manager, project administrators and HR may."""
        self.object = self.get_object()
        if not user_can_assign(request.user, self.object):
            raise PermissionDenied("You are not allowed to assign employees to this project.")

        form = EmployeeProjectForm(request.POST, company=self.object.company)
        if not form.is_valid():
            context = self.get_context_data()
            context["employee_project_form"] = form
            return self.render_to_response(context)

        _, created = EmployeeProject.objects.get_or_create(
            project=self.object,
            employee=form.cleaned_data["employee"],
            defaults={"role_in_project": form.cleaned_data["role_in_project"]},
        )
        if created:
            messages.success(request, "Employee assigned to the project.")
        else:
            messages.info(request, "That employee is already assigned to this project.")
        return redirect("project_detail", pk=self.object.pk)


class AssignmentsView(SecureViewMixin, TemplateView):
    """HR's screen: put any employee of the company on any project, or take them off."""
    template_name = "operations/assignments.html"
    required_perm = ASSIGN_EMPLOYEES_PERM

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if not fmt:
            return super().get(request, *args, **kwargs)
        projects = self.get_context_data()["projects"]
        rows = [a for project in projects for a in project.employee_assignments.all()]
        who = lambda a: a.employee.user.get_full_name() or a.employee.user.email  # noqa: E731
        return export_response(fmt, title="Project assignments", name="assignments", params=request.GET, rows=rows, columns=[
            id_col(), col("Project", "project.name"), col("Project status", "project.status"), col("Employee", who),
            col("Designation", "employee.job_title"), col("Role in project", "role_in_project")])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        company = self.company
        context["form"] = kwargs.get("form") or AssignmentForm(company=company)
        from Ledgerwise.filtering import filter_bar
        from workforce.models import EmployeeProfile
        from .filters import STATUSES, filter_assignments
        queryset, filters = filter_assignments(Project.objects.filter(company=company), self.request.GET)
        for problem in filters.errors:
            messages.warning(self.request, problem)
        context["projects"] = (
            queryset.select_related("project_manager__user")
            .prefetch_related("employee_assignments__employee__user").order_by("name")
        )
        people = EmployeeProfile.objects.filter(company=company, is_active=True).select_related("user").order_by("user__first_name", "user__email")
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "q", "label": "Search", "kind": "search", "placeholder": "Project, person, designation or role", "wide": True},
            {"name": "employee", "label": "Employee", "kind": "select", "empty": "Anyone",
             "options": [(e.pk, e.user.get_full_name() or e.user.email) for e in people]},
            {"name": "status", "label": "Project status", "kind": "select", "empty": "Any status", "options": [(x, x.title()) for x in STATUSES]},
            {"name": "client", "label": "Client", "kind": "select", "empty": "Any client",
             "options": [(c.pk, c.name) for c in Client.objects.filter(company=company).order_by("name")], "advanced": True},
        ])
        return context

    def post(self, request, *args, **kwargs):
        company = self.company
        if "remove" in request.POST:
            assignment = get_object_or_404(
                EmployeeProject, pk=request.POST["remove"], project__company=company)
            assignment.delete()
            messages.success(request, "Removed from the project.")
            return redirect("project_assignments")
        form = AssignmentForm(request.POST, company=company)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))
        _, created = EmployeeProject.objects.get_or_create(
            project=form.cleaned_data["project"], employee=form.cleaned_data["employee"],
            defaults={"role_in_project": form.cleaned_data["role_in_project"]})
        messages.success(request, "Assigned." if created else "That person is already on this project.")
        return redirect("project_assignments")


class ProjectCreateView(SecureViewMixin, CreateView):
    model = Project
    form_class = ProjectWithClientForm
    template_name = "operations/project_form.html"
    required_perm = "operations.add_project"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["company"] = self.company
        return context

    def form_valid(self, form):
        with transaction.atomic():
            client = Client.objects.create(
                company=self.company,
                name=form.cleaned_data["client_name"],
                email=form.cleaned_data["client_email"],
                phone=form.cleaned_data["client_phone"],
                address=form.cleaned_data["client_address"],
            )
            project = form.save(commit=False)
            project.company = self.company
            project.client = client
            project.save()
        return redirect("company_projects", pk=project.company_id)


def _as_date(value):
    return value.date() if isinstance(value, datetime) else value


def _month_range(first, last):
    """Yield the first day of every month from `first` to `last` inclusive."""
    cur = date(first.year, first.month, 1)
    last = date(last.year, last.month, 1)
    while cur <= last:
        yield cur
        cur = date(cur.year + (cur.month == 12), 1 if cur.month == 12 else cur.month + 1, 1)


class ProjectTimelineView(SecureViewMixin, DetailView):
    """Month-by-month view of one project: hours logged, invoiced, received and expenses."""
    model = Project
    template_name = "operations/project_timeline.html"
    context_object_name = "project"

    def get_queryset(self):
        return visible_projects(self.request.user).select_related("client", "company")

    def get_object(self, queryset=None):
        project = super().get_object(queryset)
        # Invoices and payments are financial data: managers and the finance team only.
        if not user_sees_project_finances(self.request.user, project):
            raise PermissionDenied("Project finances are limited to the project manager and finance team.")
        return project

    def get_context_data(self, **kwargs):
        from finance.models import Payment, ProjectPaymentInvoice
        from operations.models import EmployeeProject
        from workforce.models import EmployeeProfile, Timesheet

        context = super().get_context_data(**kwargs)
        project = self.object
        ZERO = Decimal("0.00")

        # ---- one grouped query per source, never a query per month ----
        hours = {}      # (month, employee_id) -> [all hours, approved hours]
        for r in (Timesheet.objects.filter(project=project)
                  .annotate(m=TruncMonth("date")).values("m", "employee_id")
                  .annotate(h=Sum("hours_worked"), ah=Sum("hours_worked", filter=Q(status="approved")))):
            hours[(_as_date(r["m"]), r["employee_id"])] = [r["h"] or ZERO, r["ah"] or ZERO]

        invoiced = {_as_date(r["m"]): (r["total"] or ZERO, r["n"]) for r in (
            ProjectPaymentInvoice.objects.filter(project=project).annotate(m=TruncMonth("issue_date"))
            .values("m").annotate(total=Sum("total_amount"), n=Count("id")))}

        received = {_as_date(r["m"]): r["total"] or ZERO for r in (
            Payment.objects.filter(invoice__project=project, status="confirmed")
            .annotate(m=TruncMonth(Coalesce("paid_at", "created_at"))).values("m").annotate(total=Sum("amount")))}

        spent = {_as_date(r["m"]): r["total"] or ZERO for r in (
            Expense.objects.filter(project=project, status="approved").annotate(m=TruncMonth("expense_date"))
            .values("m").annotate(total=Sum("amount")))}

        # ---- month range: project start (or first activity) up to now / project end ----
        seen = [m for m, _ in hours] + list(invoiced) + list(received) + list(spent)
        today = date.today()
        first = project.start_date or (min(seen) if seen else today)
        last_wanted = min(today, project.end_date) if project.end_date else today
        last = max([last_wanted] + seen)
        months = list(_month_range(min([first] + seen), last))

        # ---- people: everyone assigned plus anyone who logged hours ----
        assigned = {a.employee_id: a.role_in_project for a in EmployeeProject.objects.filter(project=project)}
        ids = set(assigned) | {e for _, e in hours}
        profiles = {p.id: p for p in EmployeeProfile.objects.filter(id__in=ids).select_related("user")}

        rows = []
        balance = ZERO   # running amount still owed by the client at the end of each month
        tot = {"hours": ZERO, "approved": ZERO, "invoiced": ZERO, "received": ZERO, "spent": ZERO, "invoices": 0}
        for m in months:
            h = sum((v[0] for (mm, _), v in hours.items() if mm == m), ZERO)
            ah = sum((v[1] for (mm, _), v in hours.items() if mm == m), ZERO)
            inv, n = invoiced.get(m, (ZERO, 0))
            rec, exp = received.get(m, ZERO), spent.get(m, ZERO)
            balance += inv - rec
            rows.append({"month": m, "hours": h, "approved": ah, "invoiced": inv, "invoices": n, "received": rec,
                             "outstanding": balance, "spent": exp,
                             "per_hour": (inv / h).quantize(Decimal("0.01")) if h else None})
            for k, v in (("hours", h), ("approved", ah), ("invoiced", inv), ("received", rec), ("spent", exp)):
                tot[k] += v
            tot["invoices"] += n

        people = []
        for pid, prof in profiles.items():
            per_month = [(hours.get((m, pid)) or [ZERO, ZERO])[0] for m in months]
            people.append({
                "name": prof.user.get_full_name() or prof.user.email, "title": prof.job_title,
                "role": assigned.get(pid, "Logged hours (not assigned)"), "per_month": per_month,
                "total": sum(per_month, ZERO)})
        people.sort(key=lambda p: -p["total"])

        # ---- optional date filter: show only the months that touch the chosen period ----
        from Ledgerwise import analytics
        import calendar
        registered = timezone.localtime(project.created_at).date()
        period = analytics.resolve_period(self.request.GET, earliest=registered, default="all")
        for problem in period.errors:
            messages.warning(self.request, problem)
        if not period.is_default:
            keep = [i for i, m in enumerate(months)
                    if m <= period.end and m.replace(day=calendar.monthrange(m.year, m.month)[1]) >= period.start]
            outstanding_at_end = rows[keep[-1]]["outstanding"] if keep else ZERO
            rows = [rows[i] for i in keep]
            for person in people:
                person["per_month"] = [person["per_month"][i] for i in keep]
                person["total"] = sum(person["per_month"], ZERO)
            months = [months[i] for i in keep]
            tot = {"hours": sum((r["hours"] for r in rows), ZERO), "approved": sum((r["approved"] for r in rows), ZERO),
                   "invoiced": sum((r["invoiced"] for r in rows), ZERO), "received": sum((r["received"] for r in rows), ZERO),
                   "spent": sum((r["spent"] for r in rows), ZERO), "invoices": sum(r["invoices"] for r in rows)}
            people.sort(key=lambda p: -p["total"])
        else:
            outstanding_at_end = tot["invoiced"] - tot["received"]
        context.update(
            period=period, period_form=analytics.filter_values(period, self.request.GET),
            period_presets=[("all", "Whole history")] + list(analytics.PRESETS), registered=registered,
            rows=rows, people=people, totals=tot, outstanding=outstanding_at_end,
            per_hour=(tot["invoiced"] / tot["hours"]).quantize(Decimal("0.01")) if tot["hours"] else None,
            months=months, started=months[0] if months else None,
            chart={"labels": [m.strftime("%b %Y") for m in months],
                       "hours": [float(r["hours"]) for r in rows],
                       "invoiced": [float(r["invoiced"]) for r in rows],
                       "received": [float(r["received"]) for r in rows]},
        )
        return context



# --------------------------------------------------------------------------- edit and delete (administrators)

from django.urls import reverse
from Ledgerwise.crud import CompanyDeleteView, CompanyUpdateView, plural


class ProjectUpdateView(CompanyUpdateView):
    """Edit a project and its client details together (needs ``operations.change_project``)."""
    model = Project
    form_class = ProjectWithClientForm
    template_name = "operations/project_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["company"] = self.company
        context["is_edit"] = True
        return context

    def get_cancel_url(self):
        return reverse("project_detail", args=[self.object.pk]) if getattr(self, "object", None) else reverse("dashboard")

    def form_valid(self, form):
        with transaction.atomic():
            project = form.save(commit=False)
            client = project.client or Client(company=self.company)
            client.name = form.cleaned_data["client_name"]
            client.email = form.cleaned_data["client_email"]
            client.phone = form.cleaned_data["client_phone"]
            client.address = form.cleaned_data["client_address"]
            client.save()
            project.client = client
            project.save()
        messages.success(self.request, "Project updated.")
        return redirect("project_detail", pk=project.pk)


class ProjectDeleteView(CompanyDeleteView):
    """Delete a project that has no money history. Anything with expenses, payments or paid hours is locked."""
    model = Project
    heading = "Delete project"

    def get_cancel_url(self):
        return reverse("project_detail", args=[self.object.pk]) if getattr(self, "object", None) else reverse("dashboard")

    def get_success_url(self):
        return reverse("company_projects", args=[self.request.user.company_id])

    def blocked_reason(self, project):
        from finance.models import Payment
        from workforce.models import Timesheet
        if project.expenses.exists():
            return ("This project has expenses, so deleting it would erase financial history. "
                    "Set its status to Completed instead, or delete the expenses first.")
        if Payment.objects.filter(invoice__project=project).exists():
            return "Payments were recorded against this project's invoices, so it cannot be deleted. Set it to Completed instead."
        if Timesheet.objects.filter(project=project, payed_status="paid").exists():
            return "Hours on this project have already been paid in payroll, so it cannot be deleted. Set it to Completed instead."
        return None

    def impact(self, project):
        from workforce.models import Timesheet
        lines = []
        for count, word in ((project.employee_assignments.count(), "team assignment"),
                            (Timesheet.objects.filter(project=project).count(), "timesheet"),
                            (project.payment_invoices.count(), "client invoice")):
            if count:
                lines.append(plural(count, word))
        return lines
