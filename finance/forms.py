from decimal import Decimal

from django import forms
from django.db.models import Q
from .models import Expense, MonthlyTarget, Overhead, PaymentAccount, PaymentMethod, ProjectPaymentInvoice, ShortfallAlert
from operations.models import Project
from django.utils import timezone
from .models import Invoice, Payment, PaymentStatus
from operations.models import Project


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["project", "category", "amount", "description", "expense_date"]
        widgets = {
            "expense_date": forms.DateInput(
                attrs={"type": "date", "class": "form-control"}
            ),
            "amount": forms.NumberInput(
                attrs={"class": "form-control mono", "step": "0.01", "min": "0", "placeholder": "0.00"}
            ),
            "description": forms.Textarea(
                attrs={"class": "form-control", "rows": 3, "placeholder": "Briefly describe the expense…"}
            ),
            "project": forms.Select(
                attrs={"class": "form-control"}
            ),
            "category": forms.Select(
                attrs={"class": "form-control"}
            ),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        super().__init__(*args, **kwargs)

        self.fields["project"].queryset = Project.objects.filter(
            company_id=user.company_id,
            employee_assignments__employee=user.employee_profile,
        )
        self.fields["category"].queryset = self.fields["category"].queryset.filter(
            company_id=user.company_id, is_active=True
        )
        # Let the model's own checks (same company, amount, date) run during form validation.
        self.instance.company_id = user.company_id
        self.instance.employee = user.employee_profile

       
        for field in self.fields.values():
            if "class" not in field.widget.attrs:
                field.widget.attrs["class"] = "form-control"




class CompanyExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["category", "amount", "description", "expense_date"]

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        company_id = self.user.company_id if self.user else None
        self.fields["category"].queryset = self.fields["category"].queryset.filter(
            company_id=company_id, is_active=True
        )
        if self.user:
            self.instance.company_id = company_id
            self.instance.employee = getattr(self.user, "employee_profile", None)





class ClientBillingInvoiceForm(forms.ModelForm):
    class Meta:
        model = Invoice
        fields = [
            "project",
            "invoice_no",
            "issue_date",
            "due_date",
            "subtotal",
            "tax_percentage",
            "discount_amount",
            "notes",
        ]
        widgets = {
            "issue_date": forms.DateInput(attrs={"type": "date"}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        if user and user.company:
            self.fields["project"].queryset = Project.objects.filter(
                company=user.company,
                client__isnull=False
            ).select_related("client")

        self.fields["issue_date"].initial = timezone.now().date()
        self.fields["due_date"].initial = timezone.now().date()

    def clean_project(self):
        project = self.cleaned_data.get("project")
        if not project.client:
            raise forms.ValidationError("Selected project must have a client.")
        return project


class ProjectPaymentInvoiceForm(forms.ModelForm):
    class Meta:
        model = ProjectPaymentInvoice
        fields = ["project", "amount", "currency", "payment_account", "description", "tax_percentage", "discount_amount", "due_date"]
        widgets = {
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop("user")
        super().__init__(*args, **kwargs)
        self.fields["project"].queryset = Project.objects.filter(company_id=user.company_id)
        self.instance.company_id = user.company_id
        # Only this company's accounts, and only active ones (an inactive one stays if the invoice already uses it).
        accounts = PaymentAccount.objects.filter(company_id=user.company_id)
        keep = self.instance.payment_account_id
        self.fields["payment_account"].queryset = accounts.filter(Q(is_active=True) | Q(pk=keep)) if keep else accounts.filter(is_active=True)
        self.fields["payment_account"].empty_label = "Not chosen yet"
        company_currency = getattr(getattr(user, "company", None), "currency", "") or "USD"
        if not self.instance.pk and company_currency in dict(self.fields["currency"].choices):
            self.fields["currency"].initial = company_currency
        self.company_currency = company_currency

    def clean(self):
        cleaned = super().clean()
        # Keep the budget check in clean() so it can see the chosen currency (field order is not guaranteed).
        amount, project, currency = cleaned.get("amount"), cleaned.get("project"), cleaned.get("currency")
        if amount is not None and project and currency == self.company_currency:
            # The project budget is in the company currency, so it can only be compared with invoices in that currency.
            invoiced = sum(
                (inv.amount for inv in project.payment_invoices.filter(currency=self.company_currency).exclude(pk=self.instance.pk)),
                Decimal("0"),
            )
            remaining = project.budget - invoiced
            if amount > remaining:
                self.add_error("amount", f"Amount cannot exceed remaining project budget ({remaining}).")
        return cleaned


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "payment_method", "payment_account", "status", "transaction_ref", "paid_at"]
        widgets = {
            "status": forms.Select(choices=PaymentStatus.choices),
            "payment_method": forms.Select(choices=PaymentMethod.choices),
            "paid_at": forms.DateTimeInput(attrs={"type": "datetime-local"})
        }

    def __init__(self, *args, **kwargs):
        self.invoice = kwargs.pop("invoice")
        super().__init__(*args, **kwargs)
        self.instance.invoice = self.invoice
        self.instance.company_id = self.invoice.company_id
        accounts = PaymentAccount.objects.filter(company_id=self.invoice.company_id)
        keep = self.instance.payment_account_id
        self.fields["payment_account"].queryset = accounts.filter(Q(is_active=True) | Q(pk=keep)) if keep else accounts.filter(is_active=True)
        self.fields["payment_account"].empty_label = "Same as the invoice" if self.invoice.payment_account_id else "Not chosen"


class PaymentAccountForm(forms.ModelForm):
    class Meta:
        model = PaymentAccount
        fields = ["name", "mode", "currency", "bank_name", "account_title", "account_number", "routing_code", "notes", "is_active"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        company_id = kwargs.pop("company_id")
        super().__init__(*args, **kwargs)
        self.instance.company_id = company_id

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        taken = PaymentAccount.objects.filter(company_id=self.instance.company_id, name__iexact=name).exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError("You already have an account with this name.")
        return name


class MonthlyTargetForm(forms.ModelForm):
    month = forms.DateField(
        input_formats=["%Y-%m", "%Y-%m-%d"], widget=forms.DateInput(attrs={"type": "month"}, format="%Y-%m"),
        help_text="The month this target is for.")

    class Meta:
        model = MonthlyTarget
        fields = ["month", "amount", "notes"]

    def __init__(self, *args, **kwargs):
        company_id = kwargs.pop("company_id")
        super().__init__(*args, **kwargs)
        self.instance.company_id = company_id

    def clean_month(self):
        month = self.cleaned_data["month"].replace(day=1)
        taken = MonthlyTarget.objects.filter(company_id=self.instance.company_id, month=month).exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError("This month already has a target. Edit it instead.")
        return month


class ShortfallAlertForm(forms.ModelForm):
    class Meta:
        model = ShortfallAlert
        fields = ["status", "note"]
        widgets = {"note": forms.Textarea(attrs={"rows": 4})}


class OverheadForm(forms.ModelForm):
    class Meta:
        model = Overhead
        fields = ["category", "title", "amount", "due_date", "recurrence", "notes"]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        company_id = kwargs.pop("company_id")
        super().__init__(*args, **kwargs)
        self.instance.company_id = company_id
