"""Edit and delete for employees and timesheets, for people whose Role grants ``change_*`` / ``delete_*``.

Employees who already have payslips, and hours that were already paid, are locked: changing them would rewrite
what was paid. Deactivating an employee (``is_active``) is the safe way to stop them appearing in new payroll."""
from django import forms
from django.urls import reverse

from Ledgerwise.crud import CompanyDeleteView, CompanyUpdateView, plural

from .forms import TimesheetForm
from .models import EmployeeProfile, Timesheet, TimesheetPaymentStatus, TimesheetStatus


class EmployeeAdminForm(forms.ModelForm):
    """Only the job and pay fields. The login, company and role are managed elsewhere."""
    class Meta:
        model = EmployeeProfile
        fields = ["job_title", "role", "employment_type", "salary_type", "base_salary", "hourly_rate",
                  "pay_by_hours", "provident_fund_rate", "joining_date", "is_active"]
        widgets = {"joining_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A role from another company would be rejected by the model; do not even offer it.
        self.fields["role"].queryset = self.fields["role"].queryset.filter(company_id=self.instance.company_id)


class EmployeeUpdateView(CompanyUpdateView):
    model = EmployeeProfile
    form_class = EmployeeAdminForm
    heading = "Edit employee"

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse("employee_detail", args=[obj.pk]) if obj else reverse("dashboard")


class EmployeeDeleteView(CompanyDeleteView):
    model = EmployeeProfile
    heading = "Delete employee"

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse("employee_detail", args=[obj.pk]) if obj else reverse("dashboard")

    def get_success_url(self):
        return reverse("dashboard")

    def blocked_reason(self, employee):
        if employee.user_id == self.request.user.id:
            return "You cannot delete your own employee record."
        if employee.payroll_items.exists():
            return "This employee has payslips, so deleting them would erase pay history. Untick Active on the edit page instead."
        if employee.timesheets.filter(payed_status=TimesheetPaymentStatus.PAID).exists():
            return "This employee has paid timesheets. Untick Active on the edit page instead."
        return None

    def impact(self, employee):
        lines = []
        for count, word in ((employee.timesheets.count(), "timesheet"), (employee.leave_requests.count(), "leave request"),
                            (employee.expenses.count(), "expense"), (employee.allowances.count(), "allowance"),
                            (employee.recoveries.count(), "recovery")):
            if count:
                lines.append(plural(count, word))
        return lines


def _timesheet_locked(timesheet):
    if timesheet.payed_status == TimesheetPaymentStatus.PAID:
        return "These hours were already paid in payroll, so they can no longer be changed."
    return None


class TimesheetAdminUpdateView(CompanyUpdateView):
    model = Timesheet
    form_class = TimesheetForm
    company_field = "employee__company"
    heading = "Edit timesheet"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.object.employee.user      # offers the projects that person is assigned to
        return kwargs

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse("employee_detail", args=[obj.employee_id]) if obj else reverse("dashboard")

    def locked_reason(self, timesheet):
        return _timesheet_locked(timesheet)

    def form_valid(self, form):
        # Changed hours need approving again.
        form.instance.status = TimesheetStatus.SUBMITTED
        form.instance.approved_by = None
        return super().form_valid(form)


class TimesheetAdminDeleteView(CompanyDeleteView):
    model = Timesheet
    company_field = "employee__company"
    heading = "Delete timesheet"

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse("employee_detail", args=[obj.employee_id]) if obj else reverse("dashboard")

    def blocked_reason(self, timesheet):
        return _timesheet_locked(timesheet)
