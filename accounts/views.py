import logging

from django.contrib import messages
from django.utils import timezone
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.db.models import Count
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import DetailView

from accounts.forms import AvatarForm
from accounts.models import User
from Ledgerwise.exports import FORMATS, col, export_response, serial_col, requested_format
from Ledgerwise.security import client_ip
from Ledgerwise.mixins import visible_projects

logger = logging.getLogger(__name__)


def landing_view(request):
    return render(request, "landing.html")


LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60


def _login_throttle_key(request):
    username = request.POST.get("username", "").strip().lower()
    return f"login-fail:{client_ip(request)}:{username}"


def _login_failures(key):
    try:
        return cache.get(key, 0)
    except Exception:  # the cache being down must not lock everyone out
        logger.warning("Login throttle cache unavailable", exc_info=True)
        return 0


def _record_login_failure(key):
    try:
        cache.add(key, 0, LOGIN_LOCKOUT_SECONDS)
        cache.incr(key)
    except Exception:
        logger.warning("Login throttle cache unavailable", exc_info=True)


def _clear_login_failures(key):
    try:
        cache.delete(key)
    except Exception:
        logger.warning("Login throttle cache unavailable", exc_info=True)


def _safe_next_url(request):
    """Only follow a ?next= that stays on this site."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return "dashboard"


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        key = _login_throttle_key(request)
        if _login_failures(key) >= LOGIN_MAX_FAILURES:
            messages.error(request, "Too many failed attempts. Please wait 15 minutes and try again.")
            form = AuthenticationForm(request)
            return render(request, "login.html", {"form": form, "next": _safe_next_url(request)}, status=429)

        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            _clear_login_failures(key)
            login(request, form.get_user())
            return redirect(_safe_next_url(request))
        _record_login_failure(key)
    else:
        form = AuthenticationForm(request)

    return render(request, "login.html", {"form": form, "next": _safe_next_url(request)})


@login_required(login_url="login")
@require_POST
def logout_view(request):
    logout(request)
    return redirect("home")


@login_required(login_url="login")
def dashboard_view(request):
    company = request.user.company
    if company is None:
        # No company assigned yet: show an empty dashboard instead of crashing.
        context = {
            "company": None,
            "active_employees": [],
            "active_employees_count": 0,
            "active_projects": [],
            "active_projects_count": 0,
        }
        return render(request, "dashboard.html", context)

    active_employees = company.employees.filter(is_active=True).select_related("user", "role")
    my_projects = visible_projects(request.user)
    active_projects = my_projects.filter(status="active").select_related("project_manager__user")

    fmt = requested_format(request)
    if fmt:
        who = lambda u: (u.get_full_name() or u.email) if u else ""  # noqa: E731
        if request.GET.get("table") == "projects":
            return export_response(fmt, title="Active projects", name="active-projects", params=request.GET, rows=active_projects, columns=[
                serial_col(), col("Project", "name"), col("Project manager", lambda p: who(p.project_manager.user if p.project_manager else None))])
        return export_response(fmt, title="Active employees", name="active-employees", params=request.GET, rows=active_employees, columns=[
            serial_col(), col("Name", lambda e: who(e.user)), col("Designation", "job_title"), col("Role", "role.name")])

    context = {
        "company": company,
        "active_employees": active_employees,
        "active_employees_count": active_employees.count(),
        "active_projects": active_projects,
        "active_projects_count": active_projects.count(),
        "export_formats": FORMATS,
    }
    from Ledgerwise import analytics
    period = analytics.resolve_period(request.GET)
    for problem in period.errors:
        messages.warning(request, problem)
    context.update(_dashboard_charts(request.user, company, my_projects, period))
    context.update(period=period, period_presets=analytics.PRESETS, period_form=analytics.filter_values(period, request.GET),
                   this_year=timezone.localdate().year)
    return render(request, "dashboard.html", context)


def _dashboard_charts(user, company, my_projects, period):
    """Numbers for the dashboard charts. Money charts are only built for people who may see finances."""
    from Ledgerwise import analytics
    from Ledgerwise.mixins import FINANCE_MANAGER_PERM
    from finance.models import Expense
    from workforce.models import Timesheet

    sees_money = user.has_perm(FINANCE_MANAGER_PERM)
    data = {"sees_money": sees_money,
            "hours": analytics.hours_by_month(Timesheet.objects.filter(project__in=my_projects), period=period)}
    by_status = {}
    for status, count in my_projects.values_list("status").annotate(n=Count("id")).order_by():
        by_status[status] = count
    data["project_status"] = {"labels": [k.title() for k in by_status], "values": list(by_status.values())}
    # By default the cards show this month; once a period is chosen they total that whole period.
    pick = (lambda series: series[-1]) if period.is_default else sum
    kpis = {"hours_month": pick(data["hours"]["hours"]),
            "label": "this month" if period.is_default else period.label}
    if sees_money:
        data["cashflow"] = analytics.company_cashflow(company, period=period)
        data["projection"] = analytics.month_projection(company)
        data["margins"] = analytics.monthly_margins(company, period=period)
        data["overheads"] = analytics.overhead_by_category(company, period=period)
        data["categories"] = analytics.expense_by_category(Expense.objects.filter(company=company), period=period)
        data["budget"] = analytics.budget_usage(company.projects.all(), period=period)
        kpis["revenue_month"] = pick(data["cashflow"]["revenue"])
        kpis["expenses_month"] = pick(data["cashflow"]["expenses"])
        kpis["net_month"] = pick(data["cashflow"]["net"])
    specs = [
        {"id": "chart-hours", "type": "bar", "labels": data["hours"]["labels"], "unit": "h",
         "datasets": [{"label": "Hours", "data": data["hours"]["hours"], "color": "--chart-3"}]},
        {"id": "chart-status", "type": "doughnut", "labels": data["project_status"]["labels"],
         "datasets": [{"data": data["project_status"]["values"]}]},
    ]
    if sees_money:
        cf, cat, bud = data["cashflow"], data["categories"], data["budget"]
        specs += [
            {"id": "chart-cashflow", "type": "bar", "labels": cf["labels"], "datasets": [
                {"label": "Revenue", "data": cf["revenue"], "color": "--chart-1"},
                {"label": "Expenses", "data": cf["expenses"], "color": "--chart-4"},
                {"label": "Net", "data": cf["net"], "type": "line", "color": "--chart-2"}]},
            {"id": "chart-categories", "type": "doughnut", "labels": cat["labels"], "datasets": [{"data": cat["values"]}]},
            {"id": "chart-margin", "type": "bar", "labels": data["margins"]["labels"], "datasets": [
                {"label": "Invoiced", "data": data["margins"]["invoiced"], "color": "--chart-1"},
                {"label": "All costs", "data": data["margins"]["costs"], "color": "--chart-4"},
                {"label": "Profit", "data": data["margins"]["profit"], "type": "line", "color": "--chart-2"}]},
            {"id": "chart-overheads", "type": "doughnut", "labels": data["overheads"]["labels"], "datasets": [{"data": data["overheads"]["values"]}]},
            {"id": "chart-budget", "type": "bar", "labels": bud["labels"], "datasets": [
                {"label": "Budget", "data": bud["budget"], "color": "--chart-6"},
                {"label": "Spent", "data": bud["spent"], "color": "--chart-1"}]},
        ]
    return {"charts": data, "kpis": kpis, "chart_specs": specs}


class ProfileView(LoginRequiredMixin, DetailView):
    model = User
    template_name = "profile.html"

    def get_object(self):
        return self.request.user


@login_required
def settings_view(request):
    """Change your own password and profile picture."""
    password_form = PasswordChangeForm(request.user)
    avatar_form = AvatarForm()
    if request.method == "POST":
        if "remove_picture" in request.POST:
            if request.user.avatar:
                request.user.avatar.storage.delete(request.user.avatar.name)
                request.user.avatar = ""
                request.user.save(update_fields=["avatar"])
            messages.success(request, "Profile picture removed.")
            return redirect("settings")
        if "change_password" in request.POST:
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)  # keeps this browser signed in
                messages.success(request, "Your password was changed.")
                return redirect("settings")
        elif "upload_picture" in request.POST:
            avatar_form = AvatarForm(request.POST, request.FILES)
            if avatar_form.is_valid():
                avatar_form.save(request.user)
                messages.success(request, "Profile picture updated.")
                return redirect("settings")
    for field in password_form.fields.values():
        field.widget.attrs["class"] = "form-control"
    return render(request, "settings.html", {"password_form": password_form, "avatar_form": avatar_form})


@login_required
def avatar_view(request, pk):
    """Profile pictures are only shown to signed-in people from the same company."""
    owner = get_object_or_404(User, pk=pk)
    if not owner.avatar or (owner.pk != request.user.pk and owner.company_id != request.user.company_id):
        raise Http404
    response = FileResponse(owner.avatar.open("rb"), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"
    return response
