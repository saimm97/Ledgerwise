from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum, Q
from workforce.models import (
    PayrollRun,
    PayrollItem,
    Timesheet,
    EmployeeProfile,
    TimesheetStatus,
    SalaryType,
    TimesheetPaymentStatus,
    PayrollRunStatus,
    PayrollItemLine,
    PayrollLineKind,
    TaxSlab,
)
import datetime
from django.utils import timezone


def _working_days(start, end):
    """Monday to Friday days between two dates, both included."""
    return sum(
        1 for i in range((end - start).days + 1)
        if (start + datetime.timedelta(days=i)).weekday() < 5
    )


def _last_day_of_month(day):
    first_of_next = (day.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return first_of_next - datetime.timedelta(days=1)


MONEY = Decimal("0.01")


def _money(value):
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def monthly_income_tax(monthly_taxable):
    """Monthly income tax: the annual slab tax on twelve times the month, divided by twelve."""
    return _money(TaxSlab.annual_tax(monthly_taxable * 12) / 12)


def _period_salary(base_salary, start, end):
    """A month's salary spread over that month's working days. A period that crosses two months
    takes the right share of each month."""
    total = Decimal("0.00")
    month_start = start.replace(day=1)
    while month_start <= end:
        month_end = _last_day_of_month(month_start)
        month_days = _working_days(month_start, month_end)
        in_period = _working_days(max(month_start, start), min(month_end, end))
        if month_days:
            total += base_salary * Decimal(in_period) / Decimal(month_days)
        month_start = month_end + datetime.timedelta(days=1)
    return total


def generate_payroll(payroll_run: PayrollRun):
    """Make a payslip for every active employee, plus any former employee who still has approved,
    unpaid timesheets. All approved unpaid timesheets dated up to the end of the period are paid,
    so a timesheet approved late is paid in the next run and never lost."""
    if payroll_run.items.exists():
        raise ValidationError("This payroll run already has payslips.")

    unpaid = Q(
        timesheets__status=TimesheetStatus.APPROVED,
        timesheets__payed_status=TimesheetPaymentStatus.UNPAID,
        timesheets__date__lte=payroll_run.period_end,
    )
    employees = (
        EmployeeProfile.objects.filter(company=payroll_run.company)
        .filter(Q(is_active=True) | unpaid)
        .distinct()
    )

    num_working_days = _working_days(payroll_run.period_start, payroll_run.period_end)
    expected_hours = Decimal(num_working_days * 8)

    with transaction.atomic():
        for employee in employees:
            timesheets = Timesheet.objects.filter(
                employee=employee,
                status=TimesheetStatus.APPROVED,
                payed_status=TimesheetPaymentStatus.UNPAID,
                date__lte=payroll_run.period_end,
            )
            total_hours = _money(timesheets.aggregate(total=Sum("hours_worked"))["total"] or 0)

            # ---- earnings ----
            lines = []  # (kind, label, amount)
            if employee.salary_type == SalaryType.HOURLY:
                rate = employee.hourly_rate or Decimal("0.00")
                basic = _money(total_hours * rate)
                note = f"{total_hours} h x {rate} per hour"
            else:
                base = employee.base_salary or Decimal("0.00")
                cap = _period_salary(base, payroll_run.period_start, payroll_run.period_end)
                # Former employees are only paid for the hours they worked.
                by_hours = employee.pay_by_hours or not employee.is_active
                if by_hours and expected_hours and total_hours < expected_hours:
                    basic = _money(cap * total_hours / expected_hours)
                    note = (f"Monthly salary {base}, pro-rated: "
                            f"{total_hours} of {expected_hours} expected hours")
                elif by_hours and not expected_hours:
                    basic = _money(cap)
                    note = f"Monthly salary {base}"
                else:
                    basic = _money(cap)
                    note = f"Monthly salary {base} for {num_working_days} working days"
            lines.append((PayrollLineKind.EARNING, "Basic pay", basic))

            taxable = basic
            if employee.is_active:
                for allowance in employee.allowances.filter(is_active=True):
                    lines.append((PayrollLineKind.EARNING, allowance.name, _money(allowance.amount)))
                    if allowance.taxable:
                        taxable += allowance.amount
            gross = sum((amt for k, _, amt in lines if k == PayrollLineKind.EARNING), Decimal("0.00"))

            # ---- deductions ----
            provident = _money(basic * employee.provident_fund_rate / 100)
            tax = monthly_income_tax(max(taxable - provident, Decimal("0.00")))
            if provident:
                lines.append((PayrollLineKind.DEDUCTION, f"Provident fund ({employee.provident_fund_rate}% of basic)", provident))
            if tax:
                lines.append((PayrollLineKind.DEDUCTION, "Income tax", tax))

            # Loans, advances and penalties come out of what is left, never more than is left.
            room = max(gross - provident - tax, Decimal("0.00"))
            recoveries = []
            for rec in employee.recoveries.filter(is_active=True, balance__gt=0).order_by("created_at"):
                take = _money(min(rec.monthly_installment, rec.balance, room))
                if take <= 0:
                    continue
                room -= take
                recoveries.append((rec, take))
                lines.append((PayrollLineKind.DEDUCTION, rec.label, take))
            deductions = sum((amt for k, _, amt in lines if k == PayrollLineKind.DEDUCTION), Decimal("0.00"))

            item = PayrollItem(
                payroll_run=payroll_run,
                employee=employee,
                gross_pay=gross,
                deductions=deductions,
                job_title=employee.job_title,
                salary_type=employee.salary_type,
                base_salary=employee.base_salary,
                hourly_rate=employee.hourly_rate,
                hours_worked=total_hours,
                expected_hours=expected_hours,
                working_days=num_working_days,
                basis_note=note,
            )
            item.save()
            PayrollItemLine.objects.bulk_create(
                PayrollItemLine(payroll_item=item, kind=k, label=label, amount=amt, position=n)
                for n, (k, label, amt) in enumerate(lines)
            )

            for rec, take in recoveries:
                rec.balance -= take
                if rec.balance <= 0:
                    rec.is_active = False
                rec.save()
            timesheets.update(payed_status=TimesheetPaymentStatus.PAID)

        if not payroll_run.items.exists():
            raise ValidationError("There are no employees to pay in this run.")
        payroll_run.status = PayrollRunStatus.COMPLETED
        payroll_run.processed_at = timezone.now()
        payroll_run.save()
