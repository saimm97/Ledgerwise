"""Leave rules in one place: day counting, yearly quotas, balances and the payroll helpers."""
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Ledgerwise.mixins import FINANCE_MANAGER_PERM
from workforce.models import (
    Holiday, LeaveQuotaOverride, LeaveRequest, LeaveStatus, LeaveType,
)

HALF = Decimal("0.5")
DEFAULT_LEAVE_TYPES = (
    ("Casual leave", Decimal("10"), True),
    ("Sick leave", Decimal("8"), True),
    ("Annual leave", Decimal("14"), True),
    ("Unpaid leave", None, False),
)


def ensure_default_leave_types(company):
    """Give a company the standard leave types the first time anyone needs them."""
    if not LeaveType.objects.filter(company=company).exists():
        for name, quota, paid in DEFAULT_LEAVE_TYPES:
            LeaveType.objects.create(company=company, name=name, annual_quota=quota, is_paid=paid)


def weekdays(start, end):
    return [start + datetime.timedelta(days=i) for i in range((end - start).days + 1)
            if (start + datetime.timedelta(days=i)).weekday() < 5]


def count_leave_days(company, start, end, half_day=False):
    """Working days between two dates (both included): weekdays that are not company holidays."""
    holidays = set(Holiday.objects.filter(company=company, date__gte=start, date__lte=end)
                   .values_list("date", flat=True))
    days = Decimal(sum(1 for d in weekdays(start, end) if d not in holidays))
    return days * HALF if half_day and days else days


def _round_half(value):
    return (value * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2


def quota_for(employee, leave_type, year, _carry=True):
    """Days available for the year, or None when the type has no limit.

    An override wins. Otherwise a person who joined during the year gets a share of the quota
    for the months left (rounded to half a day). With carry-forward on, last year's unused days
    are added (one year back only)."""
    if leave_type.annual_quota is None:
        return None
    override = LeaveQuotaOverride.objects.filter(employee=employee, leave_type=leave_type, year=year).first()
    if override:
        quota = override.days
    else:
        quota = leave_type.annual_quota
        if employee.joining_date.year == year:
            quota = _round_half(quota * Decimal(13 - employee.joining_date.month) / 12)
        elif employee.joining_date.year > year:
            quota = Decimal("0")
    if leave_type.carry_forward and _carry:
        left = quota_for(employee, leave_type, year - 1, _carry=False)
        if left is not None:
            quota += max(left - used_days(employee, leave_type, year - 1), Decimal("0"))
    return quota


def used_days(employee, leave_type, year, include_pending=False):
    statuses = [LeaveStatus.APPROVED] + ([LeaveStatus.PENDING] if include_pending else [])
    total = LeaveRequest.objects.filter(
        employee=employee, leave_type=leave_type, status__in=statuses, start_date__year=year,
    ).aggregate(t=Sum("days"))["t"]
    return total or Decimal("0")


def balance(employee, leave_type, year):
    """Dict for display: quota, used (approved), pending, left. quota/left are None for unlimited types."""
    quota = quota_for(employee, leave_type, year)
    used = used_days(employee, leave_type, year)
    pending = used_days(employee, leave_type, year, include_pending=True) - used
    return {"leave_type": leave_type, "quota": quota, "used": used, "pending": pending,
            "left": None if quota is None else quota - used - pending}


def check_balance(leave, include_pending):
    """Raise ValidationError when a limited leave type would go below zero."""
    if leave.leave_type.annual_quota is None:
        return
    year = leave.start_date.year
    quota = quota_for(leave.employee, leave.leave_type, year)
    already = used_days(leave.employee, leave.leave_type, year, include_pending=include_pending)
    counted = not leave._state.adding and (
        leave.status == LeaveStatus.APPROVED or (include_pending and leave.status == LeaveStatus.PENDING))
    if counted:
        already -= leave.days  # do not count the request against itself
    if already + leave.days > quota:
        raise ValidationError(f"Not enough {leave.leave_type.name} left: {quota - already} day(s) available, "
                              f"{leave.days} requested.")


def can_decide(user, leave):
    """Finance managers, or the manager of a project the employee works on. Never your own leave."""
    if not user.is_authenticated or user.company_id != leave.employee.company_id:
        return False
    if leave.employee.user_id == user.id:
        return False
    if user.has_perm(FINANCE_MANAGER_PERM):
        return True
    profile = getattr(user, "employee_profile", None)
    return profile is not None and leave.employee.project_assignments.filter(
        project__project_manager=profile).exists()


def decide(leave_id, user, approve, note=""):
    """Approve or reject a pending request. Raises PermissionDenied or ValidationError."""
    with transaction.atomic():
        leave = (LeaveRequest.objects.select_for_update()
                 .select_related("employee__user", "leave_type").get(pk=leave_id))
        if not can_decide(user, leave):
            raise PermissionDenied("You cannot decide this leave request.")
        if leave.status != LeaveStatus.PENDING:
            raise ValidationError("This request has already been decided.")
        if approve:
            check_balance(leave, include_pending=False)
        leave.status = LeaveStatus.APPROVED if approve else LeaveStatus.REJECTED
        leave.decided_by = user
        leave.decided_at = timezone.now()
        leave.decision_note = note[:255]
        leave.save()
    return leave


def cancel(leave, user):
    """The employee can cancel their own pending leave, or approved leave that has not started yet
    and has not been deducted from pay."""
    if leave.employee.user_id != user.id:
        raise PermissionDenied("This is not your leave request.")
    started = leave.start_date <= timezone.localdate()
    if leave.status == LeaveStatus.PENDING or (
            leave.status == LeaveStatus.APPROVED and not started and leave.deducted_in_id is None):
        leave.status = LeaveStatus.CANCELLED
        leave.save()
        return leave
    raise ValidationError("This request can no longer be cancelled.")


def paid_leave_days_in_period(employee, start, end):
    """Approved paid leave days that fall inside a pay period."""
    total = Decimal("0")
    for leave in LeaveRequest.objects.filter(
            employee=employee, status=LeaveStatus.APPROVED, leave_type__is_paid=True,
            start_date__lte=end, end_date__gte=start).select_related("leave_type"):
        total += count_leave_days(employee.company, max(leave.start_date, start), min(leave.end_date, end),
                                  leave.half_day)
    return total


def unpaid_leave_to_deduct(employee, period_end):
    """Approved unpaid leave that ended by the period end and that no payslip has taken off yet."""
    return list(LeaveRequest.objects.filter(
        employee=employee, status=LeaveStatus.APPROVED, leave_type__is_paid=False,
        deducted_in__isnull=True, end_date__lte=period_end,
    ).order_by("start_date"))


def daily_rate(base_salary, day):
    """One day of salary: the monthly salary over the working days of the month the leave fell in."""
    first = day.replace(day=1)
    nxt = (first + datetime.timedelta(days=32)).replace(day=1)
    month_days = len(weekdays(first, nxt - datetime.timedelta(days=1)))
    return base_salary / Decimal(month_days) if month_days else Decimal("0")
