from django.db.models import Q

from Ledgerwise.filtering import Filters
from .models import ProjectStatus

STATUSES = [s.value for s in ProjectStatus]
SORTS = {
    "newest": ("-created_at", "Recently registered"),
    "oldest": ("created_at", "Oldest registered"),
    "name": ("name", "Name A to Z"),
    "budget_high": ("-budget", "Budget, high to low"),
    "budget_low": ("budget", "Budget, low to high"),
    "start": ("-start_date", "Start date, latest first"),
}


def filter_projects(queryset, params):
    """Apply the project list filters. Returns (queryset, filters) where ``filters.errors`` lists ignored input."""
    f = Filters(params)
    q = f.text("q")
    if q:
        queryset = queryset.filter(Q(name__icontains=q) | Q(client__name__icontains=q) | Q(description__icontains=q)
                                   | Q(project_manager__user__first_name__icontains=q)
                                   | Q(project_manager__user__last_name__icontains=q))
    status = f.choice("status", STATUSES)
    if status:
        queryset = queryset.filter(status=status)
    manager = f.uuid("manager")
    if manager:
        queryset = queryset.filter(project_manager_id=manager)
    if f.text("manager") == "none":
        queryset = queryset.filter(project_manager__isnull=True)
    start, end = f.date("registered_from"), f.date("registered_to")
    if not f.date_range_error(start, end, "Registered"):
        if start:
            queryset = queryset.filter(created_at__date__gte=start)
        if end:
            queryset = queryset.filter(created_at__date__lte=end)
    start, end = f.date("started_from"), f.date("started_to")
    if not f.date_range_error(start, end, "Start date"):
        if start:
            queryset = queryset.filter(start_date__gte=start)
        if end:
            queryset = queryset.filter(start_date__lte=end)
    low, high = f.number("budget_min"), f.number("budget_max")
    if low is not None:
        queryset = queryset.filter(budget__gte=low)
    if high is not None:
        queryset = queryset.filter(budget__lte=high)
    sort = f.text("sort")
    queryset = queryset.order_by(SORTS.get(sort, SORTS["newest"])[0], "name")
    return queryset, f
