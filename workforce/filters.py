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
    return queryset, f


def filter_payroll_runs(queryset, params):
    f = Filters(params)
    status = f.choice("status", set(PayrollRunStatus.values))
    if status:
        queryset = queryset.filter(status=status)
    queryset = _date_range(f, queryset, "date_from", "date_to", "period_end__gte", "period_start__lte", "Period")
    sort = f.choice("sort", {"newest", "oldest"}) or "newest"
    return queryset.order_by("-period_start" if sort == "newest" else "period_start"), f
