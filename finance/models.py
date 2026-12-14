# from datetime import timezone
import uuid
from decimal import ROUND_HALF_UP, Decimal
from django.db import models
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone
from operations.models import Company, Project, Client

from .currencies import CURRENCY_CHOICES


class ExpenseCategory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        "operations.Company",
        on_delete=models.CASCADE,
        related_name="expense_categories"
    )

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("company", "name")
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.company.name})"




class ExpenseStatus(models.TextChoices):
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
   


class Expense(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        "operations.Company",
        on_delete=models.CASCADE,
        related_name="expenses"
    )

    project = models.ForeignKey(
        "operations.Project",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses"
    )

    employee = models.ForeignKey(
        "workforce.EmployeeProfile",
        on_delete=models.CASCADE,
        related_name="expenses"
    )

    category = models.ForeignKey(
        ExpenseCategory,
        on_delete=models.PROTECT,
        related_name="expenses"
    )

    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)

    description = models.TextField(blank=True)
    #receipt = models.FileField(upload_to="expenses/", blank=True, null=True)

    expense_date = models.DateField()

    status = models.CharField(
        max_length=20,
        choices=ExpenseStatus.choices,
        default=ExpenseStatus.SUBMITTED
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_expenses"
    )

    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
     if self.amount is not None and self.amount <= 0:
        raise ValidationError({"amount": "Amount must be greater than zero."})
     if self.expense_date and self.expense_date > timezone.localdate():
        raise ValidationError({"expense_date": "Expense date cannot be in the future."})

     if self.project_id and self.company_id:
        if self.project.company_id != self.company_id:
            raise ValidationError("Project must belong to same company.")

     if self.employee_id and self.company_id:
        if self.employee.company_id != self.company_id:
            raise ValidationError("Employee must belong to same company.")

     if self.category_id and self.company_id:
        if self.category.company_id != self.company_id:
            raise ValidationError("Category must belong to same company.")

    class Meta:
        ordering = ["-expense_date"]
        indexes = [
            models.Index(fields=["company", "status"]),
        ]

    def __str__(self):
        return f"{self.employee} - {self.amount}"



class InvoiceStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SENT = "sent", "Sent"
    PARTIAL = "partial", "Partial"
    PAID = "paid", "Paid"
    OVERDUE = "overdue", "Overdue"


class Invoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        "operations.Company",
        on_delete=models.CASCADE,
        related_name="invoices"
    )

    expense = models.OneToOneField(
    "finance.Expense",
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name="invoice"
)

    client = models.ForeignKey(
        "operations.Client",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invoices"
    )

    project = models.ForeignKey(
        "operations.Project",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoices"
    )
    
    invoice_no = models.CharField(max_length=50)
    invoice_sent = models.BooleanField(default=False)
    issue_date = models.DateField()
    due_date = models.DateField()

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    status = models.CharField(
        max_length=20,
        choices=InvoiceStatus.choices,
        default=InvoiceStatus.DRAFT
    )

    notes = models.TextField(blank=True)
    

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_invoices"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("company", "invoice_no")
        ordering = ["-issue_date"]


    def clean(self):
        if self.client and self.company:
            if self.client.company_id != self.company_id:
                raise ValidationError("Client must belong to same company.")

        if self.project and self.company:
            if self.project.company_id != self.company_id:
                raise ValidationError("Project must belong to same company.")

        if self.issue_date and self.due_date:
            if self.issue_date > self.due_date:
                raise ValidationError("Issue date cannot be after due date.")

    def calculate_totals(self):
        self.tax_amount = (self.subtotal * self.tax_percentage) / Decimal("100")
        self.total_amount = self.subtotal + self.tax_amount - self.discount_amount

    def save(self, *args, **kwargs):
        self.calculate_totals()
        self.full_clean()
        super().save(*args, **kwargs)


class InvoiceItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="items"
    )

    description = models.TextField()
    category = models.CharField(max_length=100, blank=True, null=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        editable=False
    )

    def save(self, *args, **kwargs):
        self.total = self.quantity * self.unit_price
        super().save(*args, **kwargs)

    def __str__(self):
        return self.description




def generate_invoice_no():
     return f"INV-{timezone.now().timestamp()}"

def default_issue_date():
    return timezone.now().date()


class ProjectPaymentInvoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="payment_invoices")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="payment_invoices")
    invoice_no = models.CharField(max_length=50, unique=True, default=generate_invoice_no)
    issue_date = models.DateField(default=default_issue_date)
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(
        max_length=3, choices=CURRENCY_CHOICES, default="USD",
        help_text="The currency the client pays this invoice in.",
    )
    tax_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    description = models.TextField(max_length=50,default="Project Payment Invoice")
    status = models.CharField(max_length=20, choices=InvoiceStatus.choices, default="sent")

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    invoice_sent = models.BooleanField(default=False)
    payment_account = models.ForeignKey(
        "finance.PaymentAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="invoices",
        help_text="The account the client pays into. It is shown on the invoice sent to the client.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-issue_date"]

    def clean(self):
        if self.project_id and self.company_id and self.project.company_id != self.company_id:
            raise ValidationError("Project must belong to the same company.")
        if self.payment_account_id and self.company_id and self.payment_account.company_id != self.company_id:
            raise ValidationError({"payment_account": "Choose one of your company's payment accounts."})
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Amount must be greater than zero."})
        if self.issue_date and self.due_date and self.issue_date > self.due_date:
            raise ValidationError("Issue date cannot be after due date.")

    def calculate_totals(self):
        # self.tax_amount = (self.amount * self.tax_percentage) / Decimal("100")
        # self.total_amount = self.amount + self.tax_amount - self.discount_amount
        self.tax_amount = (self.amount * self.tax_percentage / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.total_amount = (self.amount + self.tax_amount - self.discount_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        self.calculate_totals()
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def amount_paid(self):
        total_paid = self.payments.filter(status="confirmed").aggregate(
            total=models.Sum("amount")
        )["total"] or Decimal("0.00")
        return total_paid

    @property
    def balance_due(self):
        return max(self.total_amount - self.amount_paid, Decimal("0.00"))

    @property
    def effective_status(self):
        """The status as it is today. The stored status only changes when a payment is recorded,
        so an invoice that passed its due date would otherwise keep saying "sent"."""
        paid = self.amount_paid
        if paid >= self.total_amount and self.total_amount > 0:
            return InvoiceStatus.PAID
        if self.due_date < timezone.localdate():
            return InvoiceStatus.OVERDUE
        if paid > 0:
            return InvoiceStatus.PARTIAL
        return InvoiceStatus.SENT if self.invoice_sent else InvoiceStatus.DRAFT

    @property
    def effective_status_display(self):
        return InvoiceStatus(self.effective_status).label

    def update_payment_status(self):
        paid = self.amount_paid
        if paid <= 0:
            self.status = "sent" if self.invoice_sent else "draft"
        elif paid < self.total_amount:
            self.status = "partial"
        else:
            self.status = "paid"

        if self.status != "paid" and self.due_date < timezone.now().date():
            self.status = "overdue"

        super(ProjectPaymentInvoice, self).save(update_fields=["status"])

    
    
    def __str__(self):
        return f"{self.invoice_no} - {self.project.name}"



class PaymentStatus(models.TextChoices):
    PENDING = "pending", "Pending"          
    CONFIRMED = "confirmed", "Confirmed"   
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"    

class PaymentMethod(models.TextChoices):
    BANK_TRANSFER = "bank_transfer", "Bank Transfer"
    CASH = "cash", "Cash"
    JAZZCASH = "jazzcash", "JazzCash"
    EASYPAISA = "easypaisa", "EasyPaisa"
    CHEQUE = "cheque", "Cheque"
    OTHER = "other", "Other"




class Payment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="payments")
    invoice = models.ForeignKey(
    "ProjectPaymentInvoice",
    on_delete=models.CASCADE,
    related_name="payments",
    null=True,    
    blank=True   
)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")
    status = models.CharField(max_length=20,choices=PaymentStatus.choices, default=PaymentStatus.PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices,default=PaymentMethod.CASH )
    transaction_ref = models.CharField(max_length=100, blank=True)
    payment_account = models.ForeignKey(
        "finance.PaymentAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="payments",
        help_text="The account the money landed in.",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="received_payments")
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
     if self.amount is not None and self.amount <= 0:
        raise ValidationError({"amount": "Payment amount must be greater than zero."})
     if self.payment_account_id and self.company_id and self.payment_account.company_id != self.company_id:
        raise ValidationError({"payment_account": "Choose one of your company's payment accounts."})

     if not self.invoice:
        return

     if self.status in (PaymentStatus.CONFIRMED, PaymentStatus.PENDING):
        confirmed_total = self.invoice.payments.filter(
            status=PaymentStatus.CONFIRMED
        ).exclude(pk=self.pk).aggregate(
            total=models.Sum("amount")
        )["total"] or Decimal("0.00")

        if confirmed_total + self.amount > self.invoice.total_amount:
            raise ValidationError("Payment cannot exceed invoice balance.")

    def save(self, *args, **kwargs):
        if self.invoice_id:
            # A payment is always in the currency its invoice was issued in.
            self.currency = self.invoice.currency
            if not self.payment_account_id and self.invoice.payment_account_id:
                self.payment_account_id = self.invoice.payment_account_id   # it lands where the invoice said
        self.full_clean()
        super().save(*args, **kwargs)
        self.invoice.update_payment_status()

    def __str__(self):
        return f"{self.invoice.invoice_no} - {self.amount} ({self.status})"


class PaymentMode(models.TextChoices):
    LOCAL_BANK = "local_bank", "Local bank (Pakistan)"
    PAYONEER = "payoneer", "Payoneer"
    WISE = "wise", "Wise"
    US_BANK = "us_bank", "US bank transfer"
    PAYPAL = "paypal", "PayPal"
    OTHER = "other", "Other"


class PaymentAccount(models.Model):
    """An account the company is paid into: a bank account, a Payoneer or Wise profile and so on.

    A client invoice names the account the client should pay, and a payment records the account the money
    landed in, so "invoiced" and "landed" can be followed per account."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="payment_accounts")
    name = models.CharField(max_length=100, help_text="A short name you will recognise, such as 'Wise USD' or 'HBL Lahore'.")
    mode = models.CharField(max_length=20, choices=PaymentMode.choices, default=PaymentMode.LOCAL_BANK)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default="USD")
    bank_name = models.CharField(max_length=120, blank=True)
    account_title = models.CharField(max_length=120, blank=True, help_text="The name the account is held in.")
    account_number = models.CharField(max_length=64, blank=True, help_text="Account number or IBAN.")
    routing_code = models.CharField(max_length=64, blank=True, help_text="SWIFT/BIC, routing number or sort code.")
    notes = models.TextField(blank=True, help_text="Anything the client needs, such as a reference to quote.")
    is_active = models.BooleanField(default=True, help_text="Untick to stop offering this account on new invoices.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_payment_account_name_per_company")]

    @property
    def masked_number(self):
        """The account number with all but the last four characters hidden."""
        number = (self.account_number or "").replace(" ", "")
        if len(number) <= 4:
            return "****" if number else ""
        return "*" * (len(number) - 4) + number[-4:]

    def __str__(self):
        return f"{self.name} ({self.get_mode_display()}, {self.currency})"


class ShortfallStatus(models.TextChoices):
    OPEN = "open", "Open"
    EXPLAINED = "explained", "Explained"
    RESOLVED = "resolved", "Resolved"


class MonthlyTarget(models.Model):
    """How much money the company wants to have landed (received) in a month. Set by hand by an admin."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="monthly_targets")
    month = models.DateField(help_text="Stored as the first day of the month.")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, blank=True, help_text="The company currency when the target was set.")
    notes = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-month"]
        constraints = [models.UniqueConstraint(fields=["company", "month"], name="one_target_per_company_month")]

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "The target must be greater than zero."})

    def save(self, *args, **kwargs):
        if self.month:
            self.month = self.month.replace(day=1)
        if not self.currency and self.company_id:
            self.currency = self.company.currency
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.month:%B %Y} target {self.amount} {self.currency}"


class ShortfallAlert(models.Model):
    """Raised when a closed month landed less than its target. Admins explain it and track it to resolved."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="shortfall_alerts")
    target = models.ForeignKey(MonthlyTarget, on_delete=models.PROTECT, related_name="alerts")
    month = models.DateField()
    currency = models.CharField(max_length=3)
    target_amount = models.DecimalField(max_digits=12, decimal_places=2)
    landed_amount = models.DecimalField(max_digits=12, decimal_places=2)
    invoiced_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shortfall = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=20, choices=ShortfallStatus.choices, default=ShortfallStatus.OPEN)
    note = models.TextField(blank=True, max_length=1000)
    notified_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-month"]
        constraints = [models.UniqueConstraint(fields=["company", "month"], name="one_alert_per_company_month")]

    def __str__(self):
        return f"{self.month:%B %Y}: {self.shortfall} {self.currency} short"


class OverheadCategory(models.TextChoices):
    TAX = "tax", "Tax"
    RENT = "rent", "Rent and office"
    EQUIPMENT = "equipment", "Laptops and equipment"
    INTERNET = "internet", "Internet and utilities"
    SOFTWARE = "software", "Software subscriptions"
    CONTRACTORS = "contractors", "Contractors (employee salaries come from payroll)"
    OTHER = "other", "Other"


class OverheadRecurrence(models.TextChoices):
    ONCE = "once", "One-off"
    MONTHLY = "monthly", "Every month"
    QUARTERLY = "quarterly", "Every 3 months"
    YEARLY = "yearly", "Every year"


class OverheadStatus(models.TextChoices):
    DUE = "due", "Due"
    PAID = "paid", "Paid"


RECURRENCE_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def add_months(day, months):
    import calendar
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


class Overhead(models.Model):
    """A cost of running the company itself (rent, software, tax, equipment), not tied to one project.

    Tax is tracked here too: the amount, the deadline (due date) and whether it is paid."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="overheads")
    category = models.CharField(max_length=20, choices=OverheadCategory.choices)
    title = models.CharField(max_length=150)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, blank=True, help_text="The company currency.")
    due_date = models.DateField(help_text="When it must be paid. For tax this is the deadline.")
    status = models.CharField(max_length=10, choices=OverheadStatus.choices, default=OverheadStatus.DUE)
    paid_date = models.DateField(null=True, blank=True)
    recurrence = models.CharField(max_length=10, choices=OverheadRecurrence.choices, default=OverheadRecurrence.ONCE,
                                  help_text="When you mark a repeating cost as paid, the next one is created for you.")
    next_created = models.BooleanField(default=False, editable=False)
    notes = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "title"]

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Amount must be greater than zero."})

    def save(self, *args, **kwargs):
        if not self.currency and self.company_id:
            self.currency = self.company.currency
        super().save(*args, **kwargs)

    @property
    def is_overdue(self):
        return self.status == OverheadStatus.DUE and self.due_date < timezone.localdate()

    @property
    def effective_status(self):
        return "overdue" if self.is_overdue else self.status

    def mark_paid(self, paid_date=None):
        """Record that it was paid. A repeating cost gets its next entry, once."""
        if self.status == OverheadStatus.PAID:
            return None
        self.status = OverheadStatus.PAID
        self.paid_date = paid_date or timezone.localdate()
        following = None
        step = RECURRENCE_MONTHS.get(self.recurrence)
        if step and not self.next_created:
            following = Overhead.objects.create(
                company=self.company, category=self.category, title=self.title, amount=self.amount, currency=self.currency,
                due_date=add_months(self.due_date, step), recurrence=self.recurrence, notes=self.notes, created_by=self.created_by)
            self.next_created = True
        self.save()
        return following

    def __str__(self):
        return f"{self.title} ({self.due_date})"
