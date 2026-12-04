from django import forms

from .models import Allowance, EmployeeProfile, EmployeeRecovery, RecoveryKind


def _employees(company):
    return EmployeeProfile.objects.filter(company=company).select_related("user").order_by("user__first_name", "user__last_name")


class _CompanyEmployeeMixin:
    """The employee list is limited to the signed-in person's company. On edit the employee is fixed."""

    def _setup_employee(self, company):
        if not self.instance._state.adding:
            self.fields["employee"].queryset = EmployeeProfile.objects.filter(pk=self.instance.employee_id)
            self.fields["employee"].disabled = True
        else:
            self.fields["employee"].queryset = _employees(company).filter(is_active=True)
        self.fields["employee"].label_from_instance = lambda e: e.user.get_full_name() or e.user.username


class AllowanceForm(_CompanyEmployeeMixin, forms.ModelForm):
    class Meta:
        model = Allowance
        fields = ["employee", "name", "amount", "taxable", "is_active"]
        labels = {"name": "Allowance name", "amount": "Monthly amount", "taxable": "Counts towards income tax", "is_active": "Active"}

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_employee(company)
        self.fields["amount"].widget.attrs.update(min="0.01", step="0.01")


class RecoveryForm(_CompanyEmployeeMixin, forms.ModelForm):
    """Creating sets the money terms. Afterwards only the instalment, the note and the on/off switch change,
    so the history of what was taken stays truthful."""

    class Meta:
        model = EmployeeRecovery
        fields = ["employee", "kind", "description", "total_amount", "monthly_installment", "is_active"]
        labels = {"total_amount": "Total to recover", "monthly_installment": "Taken from each payroll run",
                  "description": "Note (shown on the payslip)", "is_active": "Active"}

    def __init__(self, *args, company, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_employee(company)
        for name in ("total_amount", "monthly_installment"):
            self.fields[name].widget.attrs.update(min="0.01", step="0.01")
        if not self.instance._state.adding:
            for name in ("kind", "total_amount"):
                self.fields[name].disabled = True
            self.fields["is_active"].help_text = "Switch off to stop deductions without losing the history."
        else:
            self.fields.pop("is_active")

    def clean(self):
        data = super().clean()
        kind = data.get("kind") or getattr(self.instance, "kind", None)
        if kind in (RecoveryKind.PENALTY, RecoveryKind.OTHER) and not (data.get("description") or "").strip():
            self.add_error("description", "Say what this is for: it appears on the payslip.")
        total = data.get("total_amount") or self.instance.total_amount
        installment = data.get("monthly_installment")
        if total and installment and installment > total:
            self.add_error("monthly_installment", "The instalment cannot be more than the total.")
        if not self.instance._state.adding and data.get("is_active") and (self.instance.balance or 0) <= 0:
            self.add_error("is_active", "Nothing is left to recover, so this cannot be switched back on.")
        return data
