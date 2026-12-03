"""Chart-ready numbers for the dashboard and project pages.

Every function takes an already company-scoped queryset or object and returns plain lists of
labels and floats, so the templates can hand them straight to Chart.js with ``json_script``."""
import datetime
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from finance.models import Expense, Payment
from workforce.models import Timesheet


def _num(value):
    return float(value or 0)


def month_starts(count=6, today=None):
    """The first day of each of the last ``count`` months, oldest first, ending with this month."""
    today = today or timezone.localdate()
    year, month = today.year, today.month
    months = []
    for _ in range(count):
        months.append(datetime.date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def month_label(day):
    return day.strftime("%b %y")


def _by_month(rows, months):
    """rows: iterable of (month, total) -> a list of floats lined up with ``months``."""
    totals = {}
    for month, total in rows:
        key = month.date() if isinstance(month, datetime.datetime) else month
        totals[key.replace(day=1)] = _num(total)
    return [totals.get(m, 0.0) for m in months]


def company_cashflow(company, count=6):
    """Confirmed payments received against approved expenses, month by month."""
    months = month_starts(count)
    since = months[0]
    payments = (Payment.objects.filter(company=company, status="confirmed")
                .annotate(when=Coalesce("paid_at", "created_at"))
                .filter(when__date__gte=since)
                .annotate(m=TruncMonth("when")).values_list("m").annotate(t=Sum("amount")).order_by("m"))
    expenses = (Expense.objects.filter(company=company, status="approved", expense_date__gte=since)
                .annotate(m=TruncMonth("expense_date")).values_list("m").annotate(t=Sum("amount")).order_by("m"))
    revenue = _by_month(payments, months)
    spent = _by_month(expenses, months)
    return {"labels": [month_label(m) for m in months], "revenue": revenue, "expenses": spent,
            "net": [round(r - e, 2) for r, e in zip(revenue, spent)]}


def expense_by_category(expenses, top=6):
    """Approved spend per category for an Expense queryset (the biggest ``top``)."""
    rows = (expenses.filter(status="approved").values_list("category__name")
            .annotate(t=Sum("amount")).order_by("-t")[:top])
    return {"labels": [name or "Uncategorised" for name, _ in rows], "values": [_num(t) for _, t in rows]}


def budget_usage(projects, top=6):
    """Budget against approved spend for the largest projects in a Project queryset."""
    rows = []
    for project in projects.order_by("-budget")[:top]:
        spent = Expense.objects.filter(project=project, status="approved").aggregate(t=Sum("amount"))["t"]
        rows.append((project.name, _num(project.budget), _num(spent)))
    return {"labels": [r[0] for r in rows], "budget": [r[1] for r in rows], "spent": [r[2] for r in rows]}


def hours_by_month(timesheets, count=6):
    months = month_starts(count)
    rows = (timesheets.filter(date__gte=months[0]).annotate(m=TruncMonth("date"))
            .values_list("m").annotate(t=Sum("hours_worked")).order_by("m"))
    return {"labels": [month_label(m) for m in months], "hours": _by_month(rows, months)}


def project_spend(project, count=6):
    """Cumulative approved spend by month against the project's budget."""
    months = month_starts(count)
    before = Expense.objects.filter(project=project, status="approved", expense_date__lt=months[0]).aggregate(
        t=Sum("amount"))["t"]
    rows = (Expense.objects.filter(project=project, status="approved", expense_date__gte=months[0])
            .annotate(m=TruncMonth("expense_date")).values_list("m").annotate(t=Sum("amount")).order_by("m"))
    running, total = [], _num(before)
    for value in _by_month(rows, months):
        total += value
        running.append(round(total, 2))
    return {"labels": [month_label(m) for m in months], "spent": running, "budget": [_num(project.budget)] * len(months)}


def weekly_hours(employee, weeks=8, today=None):
    """One person's logged hours for each of the last ``weeks`` weeks (Monday to Sunday)."""
    today = today or timezone.localdate()
    this_monday = today - datetime.timedelta(days=today.weekday())
    starts = [this_monday - datetime.timedelta(weeks=i) for i in reversed(range(weeks))]
    totals = {s: Decimal("0") for s in starts}
    for ts in Timesheet.objects.filter(employee=employee, date__gte=starts[0]):
        monday = ts.date - datetime.timedelta(days=ts.date.weekday())
        if monday in totals:
            totals[monday] += ts.hours_worked
    return {"labels": [s.strftime("%d %b") for s in starts], "hours": [_num(totals[s]) for s in starts]}
