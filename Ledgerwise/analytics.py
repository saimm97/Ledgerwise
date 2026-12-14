"""Chart-ready numbers for the dashboard and project pages.

Every function takes an already company-scoped queryset or object and returns plain lists of
labels and floats, so the templates can hand them straight to Chart.js with ``json_script``.

Most functions accept an optional ``period`` (see ``resolve_period``) so the same numbers can be
shown for a chosen month, year or date range instead of the default last six months."""
import calendar
import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from finance.models import Expense, MonthlyTarget, Payment, Overhead, OverheadCategory, ProjectPaymentInvoice, ShortfallAlert, ShortfallStatus
from workforce.models import EmployeeProfile, PayrollItem, Timesheet

MAX_MONTHS = 36   # a chart with more bars than this is unreadable; longer ranges show the latest 36 months

PRESETS = (
    ("6m", "Last 6 months"),
    ("this_month", "This month"),
    ("last_month", "Last month"),
    ("3m", "Last 3 months"),
    ("12m", "Last 12 months"),
    ("this_year", "This year"),
    ("last_year", "Last year"),
)
PRESET_LABELS = dict(PRESETS)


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


def _month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _add_months(day, n):
    index = day.year * 12 + day.month - 1 + n
    return datetime.date(index // 12, index % 12 + 1, 1)


@dataclass
class Period:
    """A chosen stretch of time: inclusive ``start`` and ``end`` dates plus a readable label."""
    start: datetime.date
    end: datetime.date
    label: str
    key: str = "6m"
    is_default: bool = True
    errors: list = field(default_factory=list)

    @property
    def months(self):
        """First day of every month the period touches (the latest MAX_MONTHS at most)."""
        first = self.start.replace(day=1)
        count = (self.end.year - first.year) * 12 + self.end.month - first.month + 1
        months = [_add_months(first, i) for i in range(max(count, 1))]
        return months[-MAX_MONTHS:]


def _parse_date(value):
    try:
        return datetime.date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def _preset_period(key, today, earliest=None):
    first_this = today.replace(day=1)
    if key == "all" and earliest:
        return earliest, max(today, earliest)
    if key == "this_month":
        return first_this, today
    if key == "last_month":
        first = _add_months(first_this, -1)
        return first, _month_end(first)
    if key == "3m":
        return _add_months(first_this, -2), today
    if key == "12m":
        return _add_months(first_this, -11), today
    if key == "this_year":
        return datetime.date(today.year, 1, 1), today
    if key == "last_year":
        return datetime.date(today.year - 1, 1, 1), datetime.date(today.year - 1, 12, 31)
    return _add_months(first_this, -5), today      # "6m", also the fallback


def resolve_period(params, today=None, earliest=None, default="6m"):
    """Read the date filter from a GET dict.

    Precedence: a custom ``date_from`` / ``date_to`` range, then a ``month`` (YYYY-MM), then a ``year``,
    then a ``preset`` name, then the default (last six months). ``earliest`` stops a range from starting
    before something existed (for example the day a project was registered); when it is given, an "all"
    preset ("Since registered") is also understood. ``default`` names the preset used when nothing is
    chosen. Bad input never raises: it
    is ignored and listed in ``period.errors`` so the page can say so."""
    today = today or timezone.localdate()
    errors = []
    get = (params.get if hasattr(params, "get") else dict(params).get)

    date_from, date_to = get("date_from", ""), get("date_to", "")
    if date_from or date_to:
        start, end = _parse_date(date_from), _parse_date(date_to)
        if (date_from and start is None) or (date_to and end is None):
            errors.append("One of the dates was not understood, so it was ignored.")
    if (date_from or date_to) and (start or end):
        start = start or earliest or _add_months(today.replace(day=1), -(MAX_MONTHS - 1))
        end = end or today
        if start > end:
            errors.append("The start date is after the end date, so the default period is shown.")
        else:
            if earliest and start < earliest:
                start = earliest
            label = f"{start:%d %b %Y} to {end:%d %b %Y}"
            return Period(start, end, label, key="custom", is_default=False, errors=errors)

    month = (get("month", "") or "").strip()
    if month:
        try:
            first = datetime.datetime.strptime(month, "%Y-%m").date()
            return Period(first, _month_end(first), f"{first:%B %Y}", key="month", is_default=False, errors=errors)
        except ValueError:
            errors.append("The month was not understood, so it was ignored.")

    year = (get("year", "") or "").strip()
    if year:
        if year.isdigit() and 1990 <= int(year) <= today.year + 1:
            y = int(year)
            return Period(datetime.date(y, 1, 1), datetime.date(y, 12, 31), str(y), key="year",
                          is_default=False, errors=errors)
        errors.append("The year was not understood, so it was ignored.")

    labels = dict(PRESET_LABELS, **({"all": "Since registered"} if earliest else {}))
    preset = (get("preset", "") or "").strip()
    if preset not in labels:
        preset = default if default in labels else "6m"
    start, end = _preset_period(preset, today, earliest)
    if earliest and start < earliest:
        start = earliest
    return Period(start, end, labels[preset], key=preset, is_default=(preset == default), errors=errors)


def filter_values(period, params):
    """What to show in the filter form: the user's own input, so a typed value is not lost on reload."""
    get = params.get
    return {"preset": period.key if period.key in PRESET_LABELS or period.key == "all" else get("preset", ""),
            "month": get("month", ""), "year": get("year", ""),
            "date_from": get("date_from", ""), "date_to": get("date_to", "")}


def _by_month(rows, months):
    """rows: iterable of (month, total) -> a list of floats lined up with ``months``."""
    totals = {}
    for month, total in rows:
        key = month.date() if isinstance(month, datetime.datetime) else month
        totals[key.replace(day=1)] = _num(total)
    return [totals.get(m, 0.0) for m in months]


def _window(period, count):
    """(months, first day, last day or None) for a chart: the chosen period, or the last ``count`` months."""
    if period is not None:
        return period.months, max(period.start, period.months[0]), period.end
    months = month_starts(count)
    return months, months[0], None


def _between(queryset, field, lo, hi):
    queryset = queryset.filter(**{f"{field}__gte": lo})
    return queryset.filter(**{f"{field}__lte": hi}) if hi else queryset


def company_cashflow(company, count=6, period=None):
    """Confirmed payments received against approved expenses, month by month."""
    months, lo, hi = _window(period, count)
    payments = Payment.objects.filter(company=company, status="confirmed").annotate(when=Coalesce("paid_at", "created_at"))
    payments = (_between(payments, "when__date", lo, hi)
                .annotate(m=TruncMonth("when")).values_list("m").annotate(t=Sum("amount")).order_by("m"))
    expenses = _between(Expense.objects.filter(company=company, status="approved"), "expense_date", lo, hi)
    expenses = expenses.annotate(m=TruncMonth("expense_date")).values_list("m").annotate(t=Sum("amount")).order_by("m")
    revenue = _by_month(payments, months)
    spent = _by_month(expenses, months)
    return {"labels": [month_label(m) for m in months], "revenue": revenue, "expenses": spent,
            "net": [round(r - e, 2) for r, e in zip(revenue, spent)]}


def expense_by_category(expenses, top=6, period=None):
    """Approved spend per category for an Expense queryset (the biggest ``top``)."""
    expenses = expenses.filter(status="approved")
    if period is not None:
        expenses = _between(expenses, "expense_date", period.start, period.end)
    rows = expenses.values_list("category__name").annotate(t=Sum("amount")).order_by("-t")[:top]
    return {"labels": [name or "Uncategorised" for name, _ in rows], "values": [_num(t) for _, t in rows]}


def budget_usage(projects, top=6, period=None):
    """Budget against approved spend for the largest projects in a Project queryset.

    With a ``period`` the spend is only what was approved inside that period."""
    rows = []
    for project in projects.order_by("-budget")[:top]:
        spent_qs = Expense.objects.filter(project=project, status="approved")
        if period is not None:
            spent_qs = _between(spent_qs, "expense_date", period.start, period.end)
        rows.append((project.name, _num(project.budget), _num(spent_qs.aggregate(t=Sum("amount"))["t"])))
    return {"labels": [r[0] for r in rows], "budget": [r[1] for r in rows], "spent": [r[2] for r in rows]}


def hours_by_month(timesheets, count=6, period=None):
    months, lo, hi = _window(period, count)
    rows = (_between(timesheets, "date", lo, hi).annotate(m=TruncMonth("date"))
            .values_list("m").annotate(t=Sum("hours_worked")).order_by("m"))
    return {"labels": [month_label(m) for m in months], "hours": _by_month(rows, months)}


def project_spend(project, count=6, period=None):
    """Cumulative approved spend by month against the project's budget.

    Spend from before the first month is carried in, so the line is the running total since the project began."""
    months, lo, hi = _window(period, count)
    before = Expense.objects.filter(project=project, status="approved", expense_date__lt=lo).aggregate(
        t=Sum("amount"))["t"]
    expenses = _between(Expense.objects.filter(project=project, status="approved"), "expense_date", lo, hi)
    rows = expenses.annotate(m=TruncMonth("expense_date")).values_list("m").annotate(t=Sum("amount")).order_by("m")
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


# --- Month-end projection ---------------------------------------------------------------------
# How much of an unpaid invoice we expect to receive before the month ends: (low, expected, high).
COLLECT_DUE_THIS_MONTH = (Decimal("0.5"), Decimal("0.8"), Decimal("1.0"))
COLLECT_OVERDUE = (Decimal("0"), Decimal("0.2"), Decimal("0.4"))
HISTORY_MONTHS = 3   # full months used as the run rate for what is still to be invoiced


def _range(low, expected, high):
    return {"low": round(_num(low), 2), "expected": round(_num(expected), 2), "high": round(_num(high), 2)}


def month_projection(company, today=None):
    """Where this month is likely to end, in the company's own currency.

    Invoiced: what has been issued this month, or the run rate of the last full months if that is more.
    Landed: payments already received this month, plus a share of what is still owed and due or late.
    Invoices in other currencies are not converted; they are listed separately so nothing is hidden."""
    today = today or timezone.localdate()
    start, end = today.replace(day=1), _month_end(today)
    currency = company.currency
    issued_qs = ProjectPaymentInvoice.objects.filter(company=company).exclude(status="draft")
    mine = issued_qs.filter(currency=currency)

    issued = mine.filter(issue_date__range=(start, end)).aggregate(t=Sum("total_amount"))["t"] or Decimal("0")

    first = mine.order_by("issue_date").values_list("issue_date", flat=True).first()
    months = [m for m in (_add_months(start, -n) for n in range(HISTORY_MONTHS, 0, -1)) if first and m >= first.replace(day=1)]
    history = []
    if months:
        rows = (mine.filter(issue_date__gte=months[0], issue_date__lt=start).annotate(m=TruncMonth("issue_date"))
                .values_list("m").annotate(t=Sum("total_amount")).order_by("m"))
        history = _by_month(rows, months)
    if history:
        typical = [Decimal(str(h)) for h in (min(history), sum(history) / len(history), max(history))]
        invoiced = [max(issued, t) for t in typical]
    else:
        invoiced = [issued] * 3

    landed = (Payment.objects.filter(company=company, status="confirmed", currency=currency)
              .annotate(when=Coalesce("paid_at", "created_at")).filter(when__date__range=(start, end))
              .aggregate(t=Sum("amount"))["t"] or Decimal("0"))
    unpaid = mine.annotate(paid=Coalesce(Sum("payments__amount", filter=Q(payments__status="confirmed")), Decimal("0")))
    due_now = overdue = Decimal("0")
    for inv in unpaid.filter(due_date__lte=end):
        balance = max(inv.total_amount - inv.paid, Decimal("0"))
        if inv.due_date < today:
            overdue += balance
        else:
            due_now += balance
    landed_range = [landed + due_now * a + overdue * b for a, b in zip(COLLECT_DUE_THIS_MONTH, COLLECT_OVERDUE)]

    target = None
    found = MonthlyTarget.objects.filter(company=company, month=start, currency=currency).first()
    if found:
        target = {"amount": _num(found.amount), "gap": round(_num(landed_range[1] - found.amount), 2)}

    others = (issued_qs.exclude(currency=currency).filter(issue_date__range=(start, end))
              .values_list("currency").annotate(t=Sum("total_amount")).order_by("currency"))
    return {
        "currency": currency, "month_label": today.strftime("%B %Y"), "days_left": (end - today).days,
        "has_history": bool(history), "history_months": len(history),
        "invoiced": _range(*invoiced), "invoiced_so_far": _num(issued),
        "landed": _range(*landed_range), "landed_so_far": _num(landed),
        "due_this_month": _num(due_now), "overdue_balance": _num(overdue),
        "other_currencies": [{"currency": c, "issued": _num(t)} for c, t in others],
        "target": target, "open_alerts": ShortfallAlert.objects.filter(company=company, status=ShortfallStatus.OPEN).count(),
    }


def monthly_totals(company, months, currency=None):
    """Invoiced and landed per month, in one currency: {first day of month: {"invoiced": x, "landed": y}}.

    Invoiced is what was issued (drafts left out). Landed is confirmed payments actually received."""
    currency = currency or company.currency
    months = sorted(months)
    if not months:
        return {}
    lo, hi = months[0], _month_end(months[-1])
    invoices = (ProjectPaymentInvoice.objects.filter(company=company, currency=currency, issue_date__range=(lo, hi))
                .exclude(status="draft").annotate(m=TruncMonth("issue_date")).values_list("m").annotate(t=Sum("total_amount")))
    payments = (Payment.objects.filter(company=company, currency=currency, status="confirmed")
                .annotate(when=Coalesce("paid_at", "created_at")).filter(when__date__range=(lo, hi))
                .annotate(m=TruncMonth("when")).values_list("m").annotate(t=Sum("amount")))
    invoiced, landed = _by_month(invoices, months), _by_month(payments, months)
    return {m: {"invoiced": i, "landed": l} for m, i, l in zip(months, invoiced, landed)}


GRACE_DAYS = 3                           # a month is checked this many days after it ends, so late payments can land
SHORTFALL_TOLERANCE = Decimal("0.05")    # a shortfall of up to 5% of the target does not raise an alert


def month_is_closed(month, today=None):
    today = today or timezone.localdate()
    return today > _month_end(month) + datetime.timedelta(days=GRACE_DAYS)


def _by_month_sum(queryset, field, amount, months):
    rows = (queryset.annotate(m=TruncMonth(field)).values_list("m").annotate(t=Sum(amount)).order_by("m"))
    return _by_month(rows, months)


def monthly_margins(company, count=12, period=None):
    """Month by month: invoiced against everything it cost, after company overheads and payroll.

    Costs are counted in the month they belong to: project and staff expenses by expense date (approved only),
    overheads by due date (paid or not), payroll by the end of the pay period (completed runs).
    Margin is measured on what was invoiced; landed (cash received) is shown beside it."""
    months, lo, hi = _window(period, count)
    totals = monthly_totals(company, months)
    approved = _between(Expense.objects.filter(company=company, status="approved"), "expense_date", lo, hi)
    project_exp = _by_month_sum(approved.filter(project__isnull=False), "expense_date", "amount", months)
    claims = _by_month_sum(approved.filter(project__isnull=True), "expense_date", "amount", months)
    overheads = _by_month_sum(_between(Overhead.objects.filter(company=company), "due_date", lo, hi), "due_date", "amount", months)
    payroll = _by_month_sum(_between(PayrollItem.objects.filter(payroll_run__company=company, payroll_run__status="completed"),
                                     "payroll_run__period_end", lo, hi), "payroll_run__period_end", "gross_pay", months)
    rows = []
    for i, m in enumerate(months):
        invoiced, landed = totals[m]["invoiced"], totals[m]["landed"]
        costs = round(project_exp[i] + claims[i] + overheads[i] + payroll[i], 2)
        profit = round(invoiced - costs, 2)
        rows.append({"label": month_label(m), "invoiced": invoiced, "landed": landed, "project_expenses": project_exp[i],
                     "staff_claims": claims[i], "overheads": overheads[i], "payroll": payroll[i], "costs": costs, "profit": profit,
                     "margin": round(profit / invoiced * 100, 1) if invoiced else None})
    keys = ("invoiced", "landed", "project_expenses", "staff_claims", "overheads", "payroll", "costs", "profit")
    total = {k: round(sum(r[k] for r in rows), 2) for k in keys}
    total["margin"] = round(total["profit"] / total["invoiced"] * 100, 1) if total["invoiced"] else None
    return {"rows": rows, "total": total, "labels": [r["label"] for r in rows],
            "invoiced": [r["invoiced"] for r in rows], "costs": [r["costs"] for r in rows], "profit": [r["profit"] for r in rows]}


def overhead_by_category(company, period=None):
    """Company running costs per category, by due date, for a doughnut chart."""
    _, lo, hi = _window(period, 6)
    qs = _between(Overhead.objects.filter(company=company), "due_date", lo, hi)
    rows = qs.values_list("category").annotate(t=Sum("amount")).order_by("-t")
    names = dict(OverheadCategory.choices)
    return {"labels": [str(names.get(c, c)).split(" (")[0] for c, _ in rows], "values": [_num(t) for _, t in rows]}


STANDARD_MONTHLY_HOURS = 160   # turns a monthly salary into a cost per hour for people on a fixed salary


def hourly_cost(person):
    """What an hour of this person's time costs the company (hourly rate, or monthly salary over 160 hours)."""
    if person["salary_type"] == "hourly":
        return Decimal(person["hourly_rate"] or 0)
    return Decimal(person["base_salary"] or 0) / STANDARD_MONTHLY_HOURS


def project_margins(company, period):
    """Per project, for a period: invoiced, landed, approved expenses, labour and the margin left.

    This is a contribution margin: company costs (rent, software, tax) are not shared out between projects.
    Labour is approved hours times the person's cost per hour. Money is in the company currency only."""
    from operations.models import Project
    currency = company.currency
    lo, hi = period.start, period.end
    invoiced = dict(_between(ProjectPaymentInvoice.objects.filter(company=company, currency=currency).exclude(status="draft"),
                             "issue_date", lo, hi).values_list("project_id").annotate(t=Sum("total_amount")).order_by())
    paid = Payment.objects.filter(company=company, currency=currency, status="confirmed", invoice__isnull=False)
    paid = paid.annotate(when=Coalesce("paid_at", "created_at")).filter(when__date__range=(lo, hi))
    landed = dict(paid.values_list("invoice__project_id").annotate(t=Sum("amount")).order_by())
    spent = dict(_between(Expense.objects.filter(company=company, status="approved", project__isnull=False),
                          "expense_date", lo, hi).values_list("project_id").annotate(t=Sum("amount")).order_by())
    hours = (_between(Timesheet.objects.filter(project__company=company, status="approved"), "date", lo, hi)
             .values_list("project_id", "employee_id").annotate(t=Sum("hours_worked")).order_by())
    people = {p["id"]: p for p in EmployeeProfile.objects.filter(company=company)
              .values("id", "salary_type", "hourly_rate", "base_salary")}
    labour, labour_hours = {}, {}
    for project_id, employee_id, total in hours:
        labour[project_id] = labour.get(project_id, Decimal("0")) + total * hourly_cost(people[employee_id])
        labour_hours[project_id] = labour_hours.get(project_id, Decimal("0")) + total
    rows = []
    for project in Project.objects.filter(company=company).select_related("client"):
        pid = project.pk
        if not any(pid in d for d in (invoiced, landed, spent, labour)):
            continue
        rows.append(_margin_row(project.name, project.client.name if project.client_id else "", project.client_id,
                                invoiced.get(pid, 0), landed.get(pid, 0), spent.get(pid, 0), labour.get(pid, 0), labour_hours.get(pid, 0)))
    rows.sort(key=lambda r: r["profit"], reverse=True)
    return rows


def _margin_row(name, client, client_id, invoiced, landed, expenses, labour, hours):
    invoiced, landed, expenses, labour = (round(_num(v), 2) for v in (invoiced, landed, expenses, labour))
    costs = round(expenses + labour, 2)
    profit = round(invoiced - costs, 2)
    return {"name": name, "client": client, "client_id": client_id, "invoiced": invoiced, "landed": landed, "expenses": expenses,
            "labour": labour, "hours": round(_num(hours), 1), "costs": costs, "profit": profit,
            "margin": round(profit / invoiced * 100, 1) if invoiced else None}


def client_margins(company, period):
    """The same numbers added up per client."""
    grouped = {}
    for r in project_margins(company, period):
        g = grouped.setdefault(r["client_id"], {"name": r["client"] or "No client", "projects": 0, "invoiced": 0, "landed": 0,
                                                "expenses": 0, "labour": 0, "hours": 0})
        g["projects"] += 1
        for key in ("invoiced", "landed", "expenses", "labour", "hours"):
            g[key] += r[key]
    rows = []
    for g in grouped.values():
        row = _margin_row(g["name"], "", None, g["invoiced"], g["landed"], g["expenses"], g["labour"], g["hours"])
        row["projects"] = g["projects"]
        rows.append(row)
    rows.sort(key=lambda r: r["profit"], reverse=True)
    return rows


def margin_totals(rows):
    keys = ("invoiced", "landed", "expenses", "labour", "hours", "costs", "profit")
    total = {k: round(sum(r[k] for r in rows), 2) for k in keys}
    total["margin"] = round(total["profit"] / total["invoiced"] * 100, 1) if total["invoiced"] else None
    return total
