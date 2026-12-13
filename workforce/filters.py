"""Filters for timesheets, leave and payroll history. Same rules as the other filters: bad input is ignored
and reported in ``Filters.errors`` so the page still loads."""
from django.db.models import Q

from Ledgerwise.filtering import Filters

from .models import LeaveStatus, PayrollRunStatus, TimesheetPaymentStatus, TimesheetStatus


def _date_range(f, queryset, start_name, end_name, lookup_from, lookup_to, label):
    start, end = f.date(start_name), f.date(end_name)
    if not f.date_range_error(start, end, label):
        if start:
            queryset = queryset.filter(**{lookup_from: start})
        if end:
            queryset = queryset.filter(**{lookup_to: end})
    return queryset


def filter_timesheets(queryset, params, *, with_employee=False):
    f = Filters(params)
    project = f.uuid("project")
    if project:
        queryset = queryset.filter(project_id=project)
    if with_employee:
        employee = f.uuid("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)
    status = f.choice("status", set(TimesheetStatus.values))
    if status:
        queryset = queryset.filter(status=status)
    paid = f.choice("paid", set(TimesheetPaymentStatus.values))
    if paid:
        queryset = queryset.filter(payed_status=paid)
    queryset = _date_range(f, queryset, "date_from", "date_to", "date__gte", "date__lte", "Date")
    approver = f.uuid("approver")
    if approver:
        queryset = queryset.filter(approved_by_id=approver)
    low, high = f.number("hours_min"), f.number("hours_max")
    if low is not None and high is not None and low > high:
        f.errors.append("Hours: the minimum is above the maximum.")
    else:
        if low is not None:
            queryset = queryset.filter(hours_worked__gte=low)
        if high is not None:
            queryset = queryset.filter(hours_worked__lte=high)
    sort = f.choice("sort", {"newest", "oldest", "hours"}) or "newest"
    order = {"newest": ("-date",), "oldest": ("date",), "hours": ("-hours_worked", "-date")}[sort]
    return queryset.order_by(*order), f


def filter_leave(queryset, params, *, with_employee=False):
    """Leave overlapping the chosen dates (a request from 28 Dec to 3 Jan shows up for either month)."""
    f = Filters(params)
    status = f.choice("status", set(LeaveStatus.values))
    if status:
        queryset = queryset.filter(status=status)
    leave_type = f.uuid("type")
    if leave_type:
        queryset = queryset.filter(leave_type_id=leave_type)
    if with_employee:
        q = f.text("q")
        if q:
            queryset = queryset.filter(
                Q(employee__user__first_name__icontains=q) | Q(employee__user__last_name__icontains=q)
                | Q(employee__user__email__icontains=q) | Q(reason__icontains=q))
    queryset = _date_range(f, queryset, "date_from", "date_to", "end_date__gte", "start_date__lte", "Leave dates")
    half = f.choice("half_day", {"yes", "no"})
    if half:
        queryset = queryset.filter(half_day=(half == "yes"))
    approver = f.uuid("decided_by")
    if approver:
        queryset = queryset.filter(decided_by_id=approver)
    low, high = f.number("days_min"), f.number("days_max")
    if low is not None and high is not None and low > high:
        f.errors.append("Days: the minimum is above the maximum.")
    else:
        if low is not None:
            queryset = queryset.filter(days__gte=low)
        if high is not None:
            queryset = queryset.filter(days__lte=high)
    queryset = _date_range(f, queryset, "requested_from", "requested_to", "created_at__date__gte", "created_at__date__lte", "Requested")
    return queryset, f


def filter_payroll_runs(queryset, params):
    f = Filters(params)
    status = f.choice("status", set(PayrollRunStatus.values))
    if status:
        queryset = queryset.filter(status=status)
    queryset = _date_range(f, queryset, "date_from", "date_to", "period_end__gte", "period_start__lte", "Period")
    creator = f.uuid("created_by")
    if creator:
        queryset = queryset.filter(created_by_id=creator)
    queryset = _date_range(f, queryset, "processed_from", "processed_to", "processed_at__date__gte", "processed_at__date__lte", "Processed")
    sort = f.choice("sort", {"newest", "oldest"}) or "newest"
    return queryset.order_by("-period_start" if sort == "newest" else "period_start"), f


def filter_payslips(queryset, params):
    """Payslips (``PayrollItem``) for one person or a whole run: payslip number or designation, period dates, net pay."""
    f = Filters(params)
    q = f.text("q")
    if q:
        queryset = queryset.filter(Q(slip_no__icontains=q) | Q(job_title__icontains=q) | Q(employee__user__first_name__icontains=q)
                                   | Q(employee__user__last_name__icontains=q) | Q(employee__user__email__icontains=q))
    basis = f.text("salary_type")
    if basis:
        queryset = queryset.filter(salary_type=basis)
    queryset = _date_range(f, queryset, "date_from", "date_to", "payroll_run__period_end__gte", "payroll_run__period_start__lte", "Period")
    low, high = f.number("net_min"), f.number("net_max")
    if low is not None and high is not None and low > high:
        f.errors.append("Net pay: the minimum is above the maximum.")
    else:
        if low is not None:
            queryset = queryset.filter(net_pay__gte=low)
        if high is not None:
            queryset = queryset.filter(net_pay__lte=high)
    sort = f.choice("sort", {"newest", "oldest", "net_high"}) or "newest"
    order = {"newest": ("-payroll_run__period_start",), "oldest": ("payroll_run__period_start",), "net_high": ("-net_pay",)}[sort]
    return queryset.order_by(*order), f
