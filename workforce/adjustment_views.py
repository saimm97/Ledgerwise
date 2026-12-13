"""Finance screens for pay adjustments: allowances (extras) and recoveries (loans, advances, penalties).

Payroll already uses these records; these pages replace editing them in the admin. Nothing is deleted:
an entry is switched off instead, so past payslips and the history stay explainable."""
from decimal import Decimal

from django.contrib import messages
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from Ledgerwise.exports import FORMATS, col, export_response, serial_col, requested_format

from .adjustment_forms import AllowanceForm, RecoveryForm
from .models import Allowance, EmployeeProfile, EmployeeRecovery
from .views import PayrollManagerMixin


class AdjustmentsView(PayrollManagerMixin, TemplateView):
    template_name = "payroll/adjustments.html"

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if not fmt:
            return super().get(request, *args, **kwargs)
        context = self.get_context_data()
        who = lambda r: r.employee.user.get_full_name() or r.employee.user.email  # noqa: E731
        if request.GET.get("table") == "recoveries":
            return export_response(fmt, title="Loans, advances and penalties", name="recoveries", params=request.GET,
                                   rows=context["recoveries"], columns=[
                serial_col(), col("Employee", who), col("Designation", "employee.job_title"), col("Type", "get_kind_display"),
                col("Note", "description"), col("Total", "total_amount", "money"), col("Per run", "monthly_installment", "money"),
                col("Balance", "balance", "money"), col("Active", "is_active", "bool"), col("Created", "created_at", "date")])
        return export_response(fmt, title="Allowances", name="allowances", params=request.GET, rows=context["allowances"], columns=[
            serial_col(), col("Employee", who), col("Designation", "employee.job_title"), col("Allowance", "name"),
            col("Monthly amount", "amount", "money"), col("Taxable", "taxable", "bool"), col("Active", "is_active", "bool")])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        company = self.company
        employees = EmployeeProfile.objects.filter(company=company).select_related("user").order_by(
            "user__first_name", "user__last_name")
        allowances = Allowance.objects.filter(employee__company=company).select_related("employee__user")
        recoveries = EmployeeRecovery.objects.filter(employee__company=company).select_related("employee__user")

        selected = None
        employee_id = self.request.GET.get("employee")
        if employee_id:
            selected = employees.filter(pk=employee_id).first() if _is_uuid(employee_id) else None
            if selected:
                allowances = allowances.filter(employee=selected)
                recoveries = recoveries.filter(employee=selected)

        active_rec = recoveries.filter(is_active=True, balance__gt=0)
        context.update(
            employees=employees, selected=selected,
            allowances=allowances.order_by("-is_active", "employee__user__first_name", "name"),
            recoveries=recoveries.order_by("-is_active", "employee__user__first_name", "created_at"),
            monthly_allowances=allowances.filter(is_active=True).aggregate(t=Sum("amount"))["t"] or Decimal("0"),
            outstanding=active_rec.aggregate(t=Sum("balance"))["t"] or Decimal("0"),
            monthly_recoveries=active_rec.aggregate(t=Sum("monthly_installment"))["t"] or Decimal("0"),
            currency=company.currency,
        )
        return context


def _is_uuid(value):
    import uuid
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


class _FormView(PayrollManagerMixin):
    template_name = "payroll/adjustment_form.html"
    success_url = reverse_lazy("adjustments")
    heading = ""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company"] = self.company
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["heading"] = self.heading
        context["is_recovery"] = self.form_class is RecoveryForm
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Saved. It applies from the next payroll run; past payslips do not change.")
        return response


class AllowanceCreateView(_FormView, CreateView):
    form_class = AllowanceForm
    heading = "Add an allowance"


class AllowanceUpdateView(_FormView, UpdateView):
    form_class = AllowanceForm
    heading = "Edit allowance"

    def get_queryset(self):
        return Allowance.objects.filter(employee__company=self.company)


class RecoveryCreateView(_FormView, CreateView):
    form_class = RecoveryForm
    heading = "Add a loan, advance or penalty"


class RecoveryUpdateView(_FormView, UpdateView):
    form_class = RecoveryForm
    heading = "Edit deduction"

    def get_queryset(self):
        return EmployeeRecovery.objects.filter(employee__company=self.company)


class ToggleView(PayrollManagerMixin, View):
    """Switch an entry on or off. POST only."""
    model = None

    def post(self, request, pk):
        obj = get_object_or_404(self.model.objects.filter(employee__company=self.company), pk=pk)
        if not obj.is_active and isinstance(obj, EmployeeRecovery) and (obj.balance or 0) <= 0:
            messages.error(request, "Nothing is left to recover, so this cannot be switched back on.")
        else:
            obj.is_active = not obj.is_active
            obj.save(update_fields=["is_active"])
            messages.success(request, "Switched on." if obj.is_active else "Switched off. No further deductions or payments.")
        return redirect("adjustments")


class AllowanceToggleView(ToggleView):
    model = Allowance


class RecoveryToggleView(ToggleView):
    model = EmployeeRecovery
