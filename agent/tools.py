"""The things the agent may look up. Each tool is a small function that runs *as the logged-in user*.

The agent has no database access of its own. It can only call tools, a tool is only offered to a user whose role
already allows it, every tool reads only the user's own company, and nothing here returns per-person pay or bank
details. ``redact`` strips those keys as a last safety net.
"""
import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from django.db.models import Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.mixins import FINANCE_MANAGER_PERM
from finance.models import ProjectPaymentInvoice, ShortfallAlert, ShortfallStatus

SENSITIVE_KEYS = {"salary", "base_salary", "hourly_rate", "gross_pay", "net_pay", "deductions", "account_number",
                  "routing_code", "iban", "password", "token"}
NOT_ALLOWED = {"error": "not_allowed", "message": "You are not allowed to see that."}


@dataclass
class Tool:
    name: str
    description: str
    properties: dict
    perm: str | None
    run: Callable

    def schema(self):
        return {"name": self.name, "description": self.description,
                "parameters": {"type": "object", "properties": self.properties}}


TOOLS = {}


def tool(name, description, properties=None, perm=FINANCE_MANAGER_PERM):
    def register(fn):
        TOOLS[name] = Tool(name, description, properties or {}, perm, fn)
        return fn
    return register


def tools_for(user):
    """Only the tools this user's role allows. The model never hears about the others."""
    return [t for t in TOOLS.values() if t.perm is None or user.has_perm(t.perm)]


def call_tool(user, name, args):
    t = TOOLS.get(name)
    if t is None or (t.perm and not user.has_perm(t.perm)):
        return NOT_ALLOWED
    try:
        return redact(t.run(user, args if isinstance(args, dict) else {}))
    except Exception:       # a broken tool must not break the chat, and its error text may name internals
        return {"error": "tool_failed", "message": "That lookup failed."}


def redact(value):
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items() if k.lower() not in SENSITIVE_KEYS}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def _months(args, default=6):
    try:
        return max(1, min(24, int(args.get("months", default))))
    except (TypeError, ValueError):
        return default


def _period(months):
    today = timezone.localdate()
    return analytics.Period(start=analytics.month_starts(months, today)[0], end=today, label=f"last {months} months",
                            key="custom", is_default=False)


MONTHS = {"months": {"type": "integer", "description": "How many recent months to cover, 1 to 24 (default 6)."}}


@tool("month_projection", "Where this month is likely to end: low, expected and high for invoiced and for money landed "
      "(received), the month's target if one is set, and open shortfall alerts. Amounts are in the company currency.")
def month_projection(user, args):
    return analytics.month_projection(user.company)


@tool("overdue_invoices", "Client invoices that are past their due date and not fully paid, biggest balance first (top 20).")
def overdue_invoices(user, args):
    today = timezone.localdate()
    rows = (ProjectPaymentInvoice.objects.filter(company=user.company_id, due_date__lt=today).exclude(status="draft")
            .select_related("project__client")
            .annotate(paid=Coalesce(Sum("payments__amount", filter=Q(payments__status="confirmed")), Decimal("0"))))
    out = [{"invoice": i.invoice_no, "client": i.project.client.name if i.project.client_id else "", "project": i.project.name,
            "due_date": i.due_date, "days_overdue": (today - i.due_date).days, "balance": i.total_amount - i.paid,
            "currency": i.currency} for i in rows if i.total_amount > i.paid]
    out.sort(key=lambda r: r["balance"], reverse=True)
    return {"count": len(out), "invoices": out[:20]}


@tool("late_payers", "Clients ranked by how late they pay, from the last 12 months of invoices: average days late on "
      "paid invoices and how much is still overdue.")
def late_payers(user, args):
    today = timezone.localdate()
    since = today - datetime.timedelta(days=365)
    rows = (ProjectPaymentInvoice.objects.filter(company=user.company_id, issue_date__gte=since).exclude(status="draft")
            .select_related("project__client")
            .annotate(paid=Coalesce(Sum("payments__amount", filter=Q(payments__status="confirmed")), Decimal("0")),
                      last_paid=Max("payments__paid_at", filter=Q(payments__status="confirmed"))))
    clients = {}
    for i in rows:
        c = clients.setdefault(i.project.client.name if i.project.client_id else "No client",
                               {"paid_invoices": 0, "days_late": [], "overdue_invoices": 0, "overdue_balance": Decimal("0")})
        if i.paid >= i.total_amount and i.last_paid:
            c["paid_invoices"] += 1
            c["days_late"].append((i.last_paid.date() - i.due_date).days)
        elif i.due_date < today:
            c["overdue_invoices"] += 1
            c["overdue_balance"] += i.total_amount - i.paid
    out = [{"client": name, "paid_invoices": c["paid_invoices"], "overdue_invoices": c["overdue_invoices"],
            "overdue_balance": c["overdue_balance"],
            "average_days_late": round(sum(c["days_late"]) / len(c["days_late"]), 1) if c["days_late"] else None}
           for name, c in clients.items()]
    out.sort(key=lambda r: (r["average_days_late"] is None, -(r["average_days_late"] or 0), -r["overdue_balance"]))
    return {"currency_note": "Amounts are in each invoice's own currency.", "clients": out[:15]}


@tool("expense_summary", "Approved expenses by category and month, with revenue received and net, for recent months.", MONTHS)
def expense_summary(user, args):
    from finance.models import Expense
    period = _period(_months(args))
    return {"currency": user.company.currency, "period": period.label,
            "by_category": analytics.expense_by_category(Expense.objects.filter(company=user.company_id), period=period),
            "cash_flow": analytics.company_cashflow(user.company, period=period)}


@tool("margin_summary", "Company margin month by month: invoiced, landed, project expenses, staff claims, company costs "
      "(rent, software, tax), payroll TOTAL, all costs, profit and margin percent. Company-wide totals only.", MONTHS)
def margin_summary(user, args):
    data = analytics.monthly_margins(user.company, period=_period(_months(args)))
    return {"currency": user.company.currency, "months": data["rows"], "total": data["total"]}


@tool("project_margins", "Margin per project (before company costs) for recent months: invoiced, landed, costs, profit, "
      "margin percent. The ten most profitable and the five lowest margins.", MONTHS)
def project_margins(user, args):
    rows = analytics.project_margins(user.company, _period(_months(args)))
    slim = [{k: r[k] for k in ("name", "client", "invoiced", "landed", "costs", "profit", "margin")} for r in rows]
    low = sorted((r for r in slim if r["margin"] is not None), key=lambda r: r["margin"])[:5]
    return {"currency": user.company.currency, "most_profitable": slim[:10], "lowest_margin": low}


@tool("shortfall_alerts", "Months that landed less than their target, with the admin's notes and their status.")
def shortfall_alerts(user, args):
    alerts = ShortfallAlert.objects.filter(company=user.company_id).exclude(status=ShortfallStatus.RESOLVED)[:12]
    return {"alerts": [{"month": a.month.strftime("%B %Y"), "target": a.target_amount, "landed": a.landed_amount,
                        "shortfall": a.shortfall, "currency": a.currency, "status": a.status, "note": a.note} for a in alerts]}
