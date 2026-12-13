"""Filtering and sorting for the client billing list and the two expense lists.

Each function takes a queryset that is already limited to the user's company (and to what they may see), applies
whatever was typed in the filter bar, and returns ``(queryset, Filters)``. Bad input is ignored and reported in
``Filters.errors`` so the page still loads."""
from django.db.models import Case, DecimalField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from Ledgerwise.filtering import Filters

from .currencies import CURRENCY_CODES
from .models import ExpenseStatus, InvoiceStatus, PaymentStatus

ZERO = Value(0, output_field=DecimalField(max_digits=12, decimal_places=2))

INVOICE_SORTS = {
    "newest": ("Newest issued", ("-issue_date", "-created_at")),
    "oldest": ("Oldest issued", ("issue_date", "created_at")),
    "due_soon": ("Due date (soonest)", ("due_date",)),
    "due_late": ("Due date (latest)", ("-due_date",)),
    "amount_high": ("Amount (high to low)", ("-total_amount",)),
    "amount_low": ("Amount (low to high)", ("total_amount",)),
    "balance_high": ("Balance due (high to low)", ("-balance",)),
    "project": ("Project A-Z", ("project__name", "-issue_date")),
}

EXPENSE_SORTS = {
    "newest": ("Newest first", ("-expense_date", "-created_at")),
    "oldest": ("Oldest first", ("expense_date", "created_at")),
    "amount_high": ("Amount (high to low)", ("-amount",)),
    "amount_low": ("Amount (low to high)", ("amount",)),
    "category": ("Category A-Z", ("category__name", "-expense_date")),
}


def annotate_invoices(queryset):
    """Adds ``paid`` (confirmed payments), ``balance`` and ``state`` (the status as of today, in SQL) so the list can
    filter and sort on them. ``state`` mirrors ``ProjectPaymentInvoice.effective_status``."""
    today = timezone.localdate()
    return queryset.annotate(
        paid=Coalesce(Sum("payments__amount", filter=Q(payments__status=PaymentStatus.CONFIRMED)), ZERO),
    ).annotate(
        balance=ExpressionWrapper(F("total_amount") - F("paid"), output_field=DecimalField(max_digits=12, decimal_places=2)),
        state=Case(
            When(Q(paid__gte=F("total_amount")) & Q(total_amount__gt=0), then=Value(InvoiceStatus.PAID)),
            When(due_date__lt=today, then=Value(InvoiceStatus.OVERDUE)),
            When(paid__gt=0, then=Value(InvoiceStatus.PARTIAL)),
            When(invoice_sent=True, then=Value(InvoiceStatus.SENT)),
            default=Value(InvoiceStatus.DRAFT),
        ),
    )


def filter_invoices(queryset, params):
    f = Filters(params)
    queryset = annotate_invoices(queryset)

    q = f.text("q")
    if q:
        queryset = queryset.filter(
            Q(invoice_no__icontains=q) | Q(description__icontains=q) | Q(project__name__icontains=q)
            | Q(project__client__name__icontains=q) | Q(project__client__email__icontains=q)
        )
    project = f.uuid("project")
    if project:
        queryset = queryset.filter(project_id=project)
    client = f.uuid("client")
    if client:
        queryset = queryset.filter(project__client_id=client)
    state = f.choice("status", set(InvoiceStatus.values))
    if state:
        queryset = queryset.filter(state=state)
    currency = f.text("currency").upper()
    if currency:
        if currency in CURRENCY_CODES:
            queryset = queryset.filter(currency=currency)
        else:
            f.errors.append(f"'{currency}' is not a known currency.")
    if f.flag("outstanding"):
        queryset = queryset.filter(balance__gt=0)

    for field, label, lookup in (("issued", "Issue date", "issue_date"), ("due", "Due date", "due_date")):
        start, end = f.date(f"{field}_from"), f.date(f"{field}_to")
        if not f.date_range_error(start, end, label):
            if start:
                queryset = queryset.filter(**{f"{lookup}__gte": start})
            if end:
                queryset = queryset.filter(**{f"{lookup}__lte": end})

    low, high = f.number("amount_min"), f.number("amount_max")
    if low is not None and high is not None and low > high:
        f.errors.append("Amount: the minimum is above the maximum.")
    else:
        if low is not None:
            queryset = queryset.filter(total_amount__gte=low)
        if high is not None:
            queryset = queryset.filter(total_amount__lte=high)

    sort = f.choice("sort", set(INVOICE_SORTS)) or "newest"
    return queryset.order_by(*INVOICE_SORTS[sort][1]), f


def currency_totals(queryset):
    """Totals per currency (never added across currencies, since 100 PKR is not 100 USD).
    ``queryset`` must come from ``filter_invoices`` so it carries ``paid`` and ``balance``."""
    totals = {}
    for code, total, paid, balance in queryset.order_by().values_list("currency", "total_amount", "paid", "balance"):
        row = totals.setdefault(code, {"currency": code, "count": 0, "invoiced": 0, "received": 0, "outstanding": 0})
        row["count"] += 1
        row["invoiced"] += total
        row["received"] += paid
        row["outstanding"] += max(balance, 0)
    return [totals[code] for code in sorted(totals)]


def filter_expenses(queryset, params, *, with_project):
    """``with_project`` is True for the project expense list (adds the project filter)."""
    f = Filters(params)
    q = f.text("q")
    if q:
        queryset = queryset.filter(
            Q(description__icontains=q) | Q(category__name__icontains=q) | Q(employee__user__email__icontains=q)
            | Q(employee__user__first_name__icontains=q) | Q(employee__user__last_name__icontains=q)
            | Q(project__name__icontains=q)
        )
    status = f.choice("status", set(ExpenseStatus.values))
    if status:
        queryset = queryset.filter(status=status)
    category = f.uuid("category")
    if category:
        queryset = queryset.filter(category_id=category)
    employee = f.uuid("employee")
    if employee:
        queryset = queryset.filter(employee_id=employee)
    if with_project:
        project = f.uuid("project")
        if project:
            queryset = queryset.filter(project_id=project)
    currency = f.text("currency").upper()
    if currency:
        queryset = queryset.filter(currency=currency)

    start, end = f.date("date_from"), f.date("date_to")
    if not f.date_range_error(start, end, "Expense date"):
        if start:
            queryset = queryset.filter(expense_date__gte=start)
        if end:
            queryset = queryset.filter(expense_date__lte=end)

    low, high = f.number("amount_min"), f.number("amount_max")
    if low is not None and high is not None and low > high:
        f.errors.append("Amount: the minimum is above the maximum.")
    else:
        if low is not None:
            queryset = queryset.filter(amount__gte=low)
        if high is not None:
            queryset = queryset.filter(amount__lte=high)

    sort = f.choice("sort", set(EXPENSE_SORTS)) or "newest"
    return queryset.order_by(*EXPENSE_SORTS[sort][1]), f
