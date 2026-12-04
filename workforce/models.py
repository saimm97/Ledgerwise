from django.db import models
import uuid
import datetime
from enum import StrEnum
from django.core.exceptions import ValidationError
from django.contrib.auth.models import Group
from django.db.models import Q, Sum
from decimal import Decimal
from django.core.validators import MinValueValidator,  MaxValueValidator
from django.conf import settings


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    CONTRACT = "contract"


class SalaryType(StrEnum):
    FIXED = "fixed"
    HOURLY = "hourly"

class EmployeeProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="employee_profile",
    )
    company = models.ForeignKey(
        "operations.Company",
        on_delete=models.CASCADE,
        related_name="employees",
    )
    role = models.ForeignKey(
        "accounts.Role",
        on_delete=models.SET_NULL,
        null=True,
        related_name="employees",
    )
    job_title = models.CharField(max_length=100)
    employment_type = models.CharField(
        max_length=20,
        choices=[(e.value, e.value) for e in EmploymentType],
    )
    salary_type = models.CharField(
        max_length=20,
        choices=[(s.value, s.value) for s in SalaryType],
    )
    base_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Used when salary_type = fixed",
    )
    hourly_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Used when salary_type = hourly",
    )
    pay_by_hours = models.BooleanField(
        default=False,
        help_text="Salaried staff are paid their full salary. Tick this to scale the salary by approved hours instead.",
    )
    provident_fund_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("10.00"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        help_text="Employee provident fund contribution, as a percentage of basic pay. 0 turns it off.",
    )
    joining_date = models.DateField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    
    def clean(self):
     if self.role and self.company_id:
        if self.role.company_id != self.company_id:
            raise ValidationError("Role must belong to the same company")

    def save(self, *args, **kwargs):  
        self.full_clean()
        previous_role = None
        if self.pk:
            previous_role = (
                EmployeeProfile.objects
                .filter(pk=self.pk)
                .values_list("role_id", flat=True)
                .first()
            )

        super().save(*args, **kwargs)

       
        user = self.user

        
        if previous_role != self.role_id:
            user.groups.clear()

        
        if self.role and self.role.group:
            user.groups.add(self.role.group)   


    @property
    def is_project_manager(self):
        return self.managed_projects.exists()
    

    class Meta:
     constraints = [
        models.CheckConstraint(
            condition=(
                (
                    models.Q(salary_type="fixed") &
                    models.Q(base_salary__isnull=False) &
                    models.Q(hourly_rate__isnull=True)
                ) |
                (
                    models.Q(salary_type="hourly") &
                    models.Q(hourly_rate__isnull=False) &
                    models.Q(base_salary__isnull=True)
                )
            ),
            name="salary_type_strict_validation",
        )
    ]


    def __str__(self):
        return f"{self.user.email} ({self.job_title})"



class TimesheetStatus(models.TextChoices):
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"

class TimesheetPaymentStatus(models.TextChoices):
    UNPAID = "unpaid", "Unpaid"
    PAID = "paid", "Paid"


class Timesheet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    employee = models.ForeignKey(
        "workforce.EmployeeProfile",
        on_delete=models.CASCADE,
        related_name="timesheets"
    )

    project = models.ForeignKey(
        "operations.Project",  
        on_delete=models.CASCADE,
        related_name="timesheets"
    )

    date = models.DateField()

    hours_worked = models.DecimalField(
    max_digits=5,
    decimal_places=2,
    validators=[
        MinValueValidator(Decimal("0.00")), 
        MaxValueValidator(Decimal("24.00"))  
    ]
)

    status = models.CharField(
        max_length=20,
        choices=TimesheetStatus.choices,
        default=TimesheetStatus.SUBMITTED
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_timesheets"
    )

    payed_status = models.CharField(
        max_length=20,
        choices=TimesheetPaymentStatus.choices,
        default=TimesheetPaymentStatus.UNPAID
    )

    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

  
    def clean(self):
        
        if self.employee_id and self.project_id:
            if self.employee.company != self.project.company:
                raise ValidationError("Employee and Project must belong to the same company.")

        
        if self.employee_id and self.date:
            total_hours = (
                Timesheet.objects
                .filter(employee_id=self.employee_id, date=self.date)
                .exclude(pk=self.pk)
                .aggregate(total=Sum('hours_worked'))['total'] or 0
            )
            if total_hours + (self.hours_worked or 0) > 24:
                raise ValidationError(
                    f"Cannot log more than 24 hours for {self.employee.user.email} on {self.date}. "
                    f"Already logged: {total_hours} hours."
                )
   
    def save(self, *args, **kwargs):
        self.full_clean()  
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.employee} - {self.project} - {self.date}"




class PayrollRunStatus(models.TextChoices):
   
    PROCESSING = "processing", "Processing"
    COMPLETED = "completed", "Completed"
    


class PayrollRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        "operations.Company",
        on_delete=models.CASCADE,
        related_name="payroll_runs"
    )

    period_start = models.DateField()
    period_end = models.DateField()

    status = models.CharField(
        max_length=20,
        choices=PayrollRunStatus.choices,
        default=PayrollRunStatus.PROCESSING
    )

    processed_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_payroll_runs"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # unique_together = ("company", "period_start", "period_end")
        ordering = ["-period_start"]

    def clean(self):

     if not self.company_id:
        return

     if self.period_start > self.period_end:
        raise ValidationError("Period start must be before period end.")

     overlapping = PayrollRun.objects.filter(
         company_id=self.company_id,
         period_start__lte=self.period_end,
         period_end__gte=self.period_start,
     )
     if self.pk:
         overlapping = overlapping.exclude(pk=self.pk)
     if overlapping.exists():
         raise ValidationError("This payroll period overlaps with an existing payroll run.")

    def save(self, *args, **kwargs):
       
        if self.pk:
            old = PayrollRun.objects.filter(pk=self.pk).first()
            if old and old.status == PayrollRunStatus.COMPLETED:
                raise ValidationError("Completed payroll runs cannot be modified.")

        self.full_clean()
        super().save(*args, **kwargs)



    def __str__(self):
        return f"{self.company} Payroll ({self.period_start} - {self.period_end})"
    



class PayrollItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    payroll_run = models.ForeignKey(
        PayrollRun,
        on_delete=models.CASCADE,
        related_name="items"
    )

    employee = models.ForeignKey(
        "workforce.EmployeeProfile",
        on_delete=models.CASCADE,
        related_name="payroll_items"
    )

    gross_pay = models.DecimalField(max_digits=12, decimal_places=2)
    deductions = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    net_pay = models.DecimalField(
    max_digits=12,
    decimal_places=2,
    editable=False
)

    generated_at = models.DateTimeField(auto_now_add=True)

    # --- Snapshot taken when the payslip is generated, so history never changes
    #     even if the employee's title or pay rate is edited later. ---
    slip_no = models.CharField(max_length=30, blank=True, default="")
    job_title = models.CharField(max_length=100, blank=True, default="")
    salary_type = models.CharField(max_length=20, blank=True, default="")
    base_salary = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    hourly_rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    hours_worked = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    expected_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    working_days = models.PositiveIntegerField(default=0)
    basis_note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        unique_together = ("payroll_run", "employee")
        ordering = ["-payroll_run__period_start"]


    def clean(self):
        if self.deductions > self.gross_pay:
            raise ValidationError("Deductions cannot exceed gross pay.")

  
    def save(self, *args, **kwargs):
        self.full_clean() 
        self.net_pay = self.gross_pay - self.deductions
        if not self.slip_no:
            self.slip_no = f"PS-{self.payroll_run.period_start:%Y%m}-{str(self.id)[:6].upper()}"
        super().save(*args, **kwargs)

    @property
    def earning_lines(self):
        return self.lines.filter(kind=PayrollLineKind.EARNING)

    @property
    def deduction_lines(self):
        return self.lines.filter(kind=PayrollLineKind.DEDUCTION)

    @property
    def pay_basis(self):
        """Human readable line describing how gross pay was worked out."""
        if self.basis_note:
            return self.basis_note
        if self.salary_type == SalaryType.HOURLY and self.hourly_rate is not None:
            return f"{self.hours_worked} h x {self.hourly_rate} per hour"
        if self.salary_type == SalaryType.FIXED and self.base_salary is not None:
            if self.expected_hours and self.hours_worked < self.expected_hours:
                return (f"Monthly salary {self.base_salary}, pro-rated: "
                        f"{self.hours_worked} of {self.expected_hours} expected hours")
            return f"Monthly salary {self.base_salary} for {self.working_days} working days"
        return "Gross pay"

    def __str__(self):
        return f"{self.employee} - Net: {self.net_pay}"


class PayrollLineKind(models.TextChoices):
    EARNING = "earning", "Earning"
    DEDUCTION = "deduction", "Deduction"


class PayrollItemLine(models.Model):
    """One line on a payslip (basic pay, an allowance, tax, provident fund, a loan instalment...).

    Lines are a snapshot taken when the payslip is made, so history never changes."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payroll_item = models.ForeignKey(PayrollItem, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=10, choices=PayrollLineKind.choices)
    label = models.CharField(max_length=150)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "label"]

    def __str__(self):
        return f"{self.label}: {self.amount}"


class Allowance(models.Model):
    """A fixed monthly extra on top of basic pay: internet, petrol, OPD and so on."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="allowances")
    name = models.CharField(max_length=100, help_text="For example: Internet allowance")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    taxable = models.BooleanField(default=True, help_text="Counts towards income tax.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Amount must be greater than zero."})

    def __str__(self):
        return f"{self.name} ({self.amount})"


class RecoveryKind(models.TextChoices):
    LOAN = "loan", "Loan"
    ADVANCE = "advance", "Advance salary"
    PENALTY = "penalty", "Penalty"
    OTHER = "other", "Other deduction"


class EmployeeRecovery(models.Model):
    """Money taken back from pay in instalments: a loan, an advance, a penalty or anything else.

    Each payroll run takes one instalment (never more than what is left to pay, and never more
    than the pay that is left after tax and provident fund) and lowers the balance."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="recoveries")
    kind = models.CharField(max_length=10, choices=RecoveryKind.choices, default=RecoveryKind.LOAN)
    description = models.CharField(max_length=150, blank=True)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    monthly_installment = models.DecimalField(max_digits=12, decimal_places=2)
    balance = models.DecimalField(
        max_digits=12, decimal_places=2, blank=True, null=True,
        help_text="Still to be recovered. Leave empty for a new entry: it starts at the total amount.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name_plural = "employee recoveries"

    def clean(self):
        if self.total_amount is not None and self.total_amount <= 0:
            raise ValidationError({"total_amount": "Total amount must be greater than zero."})
        if self.monthly_installment is not None and self.monthly_installment <= 0:
            raise ValidationError({"monthly_installment": "Instalment must be greater than zero."})

    def save(self, *args, **kwargs):
        if self.balance is None:
            self.balance = self.total_amount
        super().save(*args, **kwargs)

    @property
    def label(self):
        return self.description or self.get_kind_display()

    @property
    def paid_percent(self):
        """How much of the total has been recovered so far, 0 to 100."""
        if not self.total_amount:
            return 0
        done = (self.total_amount - (self.balance or 0)) / self.total_amount * 100
        return int(max(0, min(100, done)))

    def __str__(self):
        return f"{self.label} ({self.balance} left)"


class TaxSlab(models.Model):
    """One row of the income tax table for salaried people (annual income).

    Tax = fixed_tax + rate% of the income above lower_bound. Edit these rows when the
    budget changes the slabs: no code change is needed."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tax_year = models.CharField(max_length=9, help_text="For example: 2026-27")
    lower_bound = models.DecimalField(max_digits=14, decimal_places=2)
    fixed_tax = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    rate = models.DecimalField(max_digits=5, decimal_places=2, help_text="Percentage on the income above the lower bound.")
    is_active = models.BooleanField(default=True, help_text="Only active rows are used. Keep one tax year active.")

    class Meta:
        ordering = ["tax_year", "lower_bound"]

    @classmethod
    def annual_tax(cls, annual_income):
        slab = cls.objects.filter(is_active=True, lower_bound__lte=annual_income).order_by("-lower_bound").first()
        if slab is None:
            return Decimal("0.00")
        return slab.fixed_tax + (annual_income - slab.lower_bound) * slab.rate / Decimal("100")

    def __str__(self):
        return f"{self.tax_year}: from {self.lower_bound} = {self.fixed_tax} + {self.rate}%"


class LeaveType(models.Model):
    """A kind of leave a company offers. annual_quota is in days; empty means no limit (unpaid leave)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey("operations.Company", on_delete=models.CASCADE, related_name="leave_types")
    name = models.CharField(max_length=60)
    annual_quota = models.DecimalField(
        max_digits=5, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Days per year. Leave empty for no limit.",
    )
    is_paid = models.BooleanField(default=True, help_text="Unpaid leave is deducted from salary.")
    carry_forward = models.BooleanField(default=False, help_text="Unused days from last year are added to this year.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        unique_together = ("company", "name")

    def __str__(self):
        return self.name


class LeaveQuotaOverride(models.Model):
    """A different yearly quota for one employee, leave type and year."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="leave_overrides")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.CASCADE, related_name="overrides")
    year = models.PositiveSmallIntegerField()
    days = models.DecimalField(max_digits=5, decimal_places=1, validators=[MinValueValidator(Decimal("0"))])

    class Meta:
        unique_together = ("employee", "leave_type", "year")

    def clean(self):
        if self.employee_id and self.leave_type_id and self.employee.company_id != self.leave_type.company_id:
            raise ValidationError("The leave type belongs to another company.")

    def __str__(self):
        return f"{self.employee} {self.leave_type} {self.year}: {self.days}"


class Holiday(models.Model):
    """A company holiday. It does not count as a leave day."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey("operations.Company", on_delete=models.CASCADE, related_name="holidays")
    date = models.DateField()
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["date"]
        unique_together = ("company", "date")

    def __str__(self):
        return f"{self.name} ({self.date})"


class LeaveStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


class LeaveRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(EmployeeProfile, on_delete=models.CASCADE, related_name="leave_requests")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="requests")
    start_date = models.DateField()
    end_date = models.DateField()
    half_day = models.BooleanField(default=False, help_text="Only for a single day.")
    days = models.DecimalField(max_digits=5, decimal_places=1, editable=False, default=0)
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=LeaveStatus.choices, default=LeaveStatus.PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="decided_leaves")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=255, blank=True)
    # Set once an unpaid leave has been taken off a payslip, so it is deducted only once.
    deducted_in = models.ForeignKey(PayrollItem, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="leave_deductions")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date"]

    def clean(self):
        from workforce.leave import count_leave_days
        if not (self.start_date and self.end_date and self.employee_id and self.leave_type_id):
            return
        if self.employee.company_id != self.leave_type.company_id:
            raise ValidationError("The leave type belongs to another company.")
        if self.end_date < self.start_date:
            raise ValidationError("The end date cannot be before the start date.")
        if self.start_date.year != self.end_date.year:
            raise ValidationError("A request cannot run across two years. Please make one request for each year.")
        if self.half_day and self.start_date != self.end_date:
            raise ValidationError("A half day must be a single day.")
        self.days = count_leave_days(self.employee.company, self.start_date, self.end_date, self.half_day)
        if self.days <= 0:
            raise ValidationError("These dates are all weekends or holidays, so there is nothing to take off.")
        if self.status in (LeaveStatus.PENDING, LeaveStatus.APPROVED):
            clash = LeaveRequest.objects.filter(
                employee=self.employee, status__in=(LeaveStatus.PENDING, LeaveStatus.APPROVED),
                start_date__lte=self.end_date, end_date__gte=self.start_date,
            ).exclude(pk=self.pk)
            if clash.exists():
                raise ValidationError("You already have a leave request on some of these dates.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee} {self.leave_type} {self.start_date} to {self.end_date}"
