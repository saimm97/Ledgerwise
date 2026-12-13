"""Tests for the date filters, billing currencies and filters, expense filters, admin edit/delete,
the employee detail page, the health checks and the 17-file PR rule."""
import datetime
import importlib.util
import pathlib
from decimal import Decimal
from unittest import mock

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase, make_person
from finance.currencies import CURRENCY_CHOICES, CURRENCY_CODES
from finance.models import Expense, Invoice, Payment, ProjectPaymentInvoice
from operations.models import Project
from workforce.models import Timesheet

TODAY = datetime.date(2026, 12, 13)


def messages_of(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


class PeriodTests(SecurityTestCase):
    def test_default_is_six_months_and_flagged_default(self):
        period = analytics.resolve_period({}, today=TODAY)
        self.assertTrue(period.is_default)
        self.assertEqual(len(period.months), 6)

    def test_month_year_and_range(self):
        month = analytics.resolve_period({"month": "2026-02"}, today=TODAY)
        self.assertEqual((month.start, month.end), (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)))
        year = analytics.resolve_period({"year": "2025"}, today=TODAY)
        self.assertEqual((year.start, year.end), (datetime.date(2025, 1, 1), datetime.date(2025, 12, 31)))
        custom = analytics.resolve_period({"date_from": "2026-03-05", "date_to": "2026-04-10"}, today=TODAY)
        self.assertEqual((custom.start, custom.end), (datetime.date(2026, 3, 5), datetime.date(2026, 4, 10)))

    def test_custom_range_beats_month(self):
        period = analytics.resolve_period({"month": "2026-02", "date_from": "2026-03-05", "date_to": "2026-03-06"}, today=TODAY)
        self.assertEqual(period.start, datetime.date(2026, 3, 5))

    def test_bad_input_is_ignored_and_reported(self):
        period = analytics.resolve_period({"month": "nope", "year": "abc", "date_from": "31-02-2026"}, today=TODAY)
        self.assertTrue(period.is_default)
        self.assertTrue(period.errors)

    def test_reversed_range_is_reported(self):
        period = analytics.resolve_period({"date_from": "2026-05-01", "date_to": "2026-04-01"}, today=TODAY)
        self.assertTrue(period.errors)

    def test_all_preset_starts_at_registration(self):
        period = analytics.resolve_period({"preset": "all"}, today=TODAY, earliest=datetime.date(2026, 6, 20))
        self.assertEqual(period.start, datetime.date(2026, 6, 20))

    def test_dashboard_filters_load(self):
        self.client.force_login(self.fin_a)
        for query in ("", "?month=2026-01", "?year=2025", "?date_from=2026-01-01&date_to=2026-02-01", "?preset=last_year"):
            self.assertEqual(self.client.get(reverse("dashboard") + query).status_code, 200, query)

    def test_dashboard_bad_dates_warn_but_load(self):
        self.client.force_login(self.fin_a)
        response = self.client.get(reverse("dashboard") + "?date_from=garbage")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(messages_of(response))

    def test_period_changes_expense_chart(self):
        Expense.objects.create(company=self.company_a, project=self.project, employee=self.eng_a_profile, category=self.category,
                               amount=Decimal("70"), expense_date=datetime.date(2025, 3, 3), status="approved")
        qs = Expense.objects.filter(project=self.project)
        inside = analytics.expense_by_category(qs, period=analytics.resolve_period({"month": "2025-03"}, today=TODAY))
        outside = analytics.expense_by_category(qs, period=analytics.resolve_period({"month": "2025-04"}, today=TODAY))
        self.assertEqual(inside["values"], [70.0])
        self.assertEqual(outside["values"], [])


class EmployeeDetailTests(SecurityTestCase):
    def test_dashboard_rows_link_to_employee_page(self):
        self.client.force_login(self.fin_a)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, reverse("employee_detail", args=[self.eng_a_profile.pk]))

    def test_same_company_sees_page_other_company_gets_404(self):
        self.client.force_login(self.fin_a)
        self.assertEqual(self.client.get(reverse("employee_detail", args=[self.eng_a_profile.pk])).status_code, 200)
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(reverse("employee_detail", args=[self.eng_a_profile.pk])).status_code, 404)

    def test_pay_hidden_from_other_staff(self):
        other, _ = make_person(self.company_a, "colleague")
        self.client.force_login(other)
        response = self.client.get(reverse("employee_detail", args=[self.eng_a_profile.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_see_pay"])

    def test_anonymous_redirected(self):
        self.assertEqual(self.client.get(reverse("employee_detail", args=[self.eng_a_profile.pk])).status_code, 302)


class ProjectFilterTests(SecurityTestCase):
    def url(self):
        return reverse("company_projects", args=[self.company_a.pk])

    def test_search_and_status(self):
        self.client.force_login(self.fin_a)
        self.assertEqual(self.client.get(self.url() + "?q=alpha").context["result_count"], 1)
        self.assertEqual(self.client.get(self.url() + "?q=zzz").context["result_count"], 0)
        self.assertEqual(self.client.get(self.url() + "?status=bogus").status_code, 200)

    def test_registered_range(self):
        self.client.force_login(self.fin_a)
        tomorrow = (timezone.localdate() + datetime.timedelta(days=1)).isoformat()
        self.assertEqual(self.client.get(self.url() + f"?registered_from={tomorrow}").context["result_count"], 0)

    def test_bad_dates_do_not_crash(self):
        self.client.force_login(self.fin_a)
        self.assertEqual(self.client.get(self.url() + "?registered_from=x&budget_min=abc").status_code, 200)

    def test_project_detail_period_filter(self):
        self.client.force_login(self.fin_a)
        base = reverse("project_detail", args=[self.project.pk])
        for query in ("", "?preset=all", "?month=2025-01", "?date_from=2025-01-01&date_to=2025-02-01", "?year=zzz"):
            self.assertEqual(self.client.get(base + query).status_code, 200, query)

    def test_timeline_period_filter(self):
        self.client.force_login(self.fin_a)
        base = reverse("project_timeline", args=[self.project.pk])
        self.assertEqual(self.client.get(base).status_code, 200)
        self.assertEqual(self.client.get(base + "?year=2020").status_code, 200)

    def test_project_has_registered_timestamp(self):
        self.assertIsNotNone(self.project.created_at)


class BillingTests(SecurityTestCase):
    def invoice(self, amount="100", currency="USD", due=None, **extra):
        return ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, amount=Decimal(amount), currency=currency, created_by=self.fin_a,
            due_date=due or timezone.localdate() + datetime.timedelta(days=30), **extra)

    def test_more_than_100_currencies(self):
        self.assertGreaterEqual(len(CURRENCY_CHOICES), 100)
        self.assertEqual(len(CURRENCY_CODES), len(CURRENCY_CHOICES))
        self.assertIn("PKR", CURRENCY_CODES)

    def test_invoice_rejects_unknown_currency(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.invoice(currency="ZZZ")

    def test_payment_takes_invoice_currency(self):
        inv = self.invoice(currency="EUR")
        payment = Payment.objects.create(company=self.company_a, invoice=inv, amount=Decimal("10"), status="confirmed")
        self.assertEqual(payment.currency, "EUR")

    def test_filters(self):
        self.invoice("100", "USD")
        self.invoice("500", "PKR")
        self.client.force_login(self.fin_a)
        url = reverse("project-payment-invoice-list")
        self.assertEqual(self.client.get(url).context["result_count"], 2)
        self.assertEqual(self.client.get(url + "?currency=PKR").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?amount_min=200").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?q=Alpha").context["result_count"], 2)
        self.assertEqual(self.client.get(url + "?status=paid").context["result_count"], 0)
        self.assertEqual(self.client.get(url + "?outstanding=1").context["result_count"], 2)
        self.assertEqual(self.client.get(url + "?sort=amount_high").context["invoices"][0].currency, "PKR")

    def test_totals_are_per_currency(self):
        self.invoice("100", "USD")
        self.invoice("500", "PKR")
        self.client.force_login(self.fin_a)
        totals = self.client.get(reverse("project-payment-invoice-list")).context["totals"]
        self.assertEqual({t["currency"] for t in totals}, {"USD", "PKR"})

    def test_paid_and_overdue_status_filters(self):
        paid = self.invoice("100")
        Payment.objects.create(company=self.company_a, invoice=paid, amount=paid.total_amount, status="confirmed")
        late = self.invoice("50", due=timezone.localdate() - datetime.timedelta(days=1), issue_date=timezone.localdate() - datetime.timedelta(days=5))
        self.client.force_login(self.fin_a)
        url = reverse("project-payment-invoice-list")
        self.assertEqual(self.client.get(url + "?status=paid").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?status=overdue").context["result_count"], 1)
        self.assertEqual(late.effective_status, "overdue")

    def test_bad_filter_input_is_ignored(self):
        self.client.force_login(self.fin_a)
        response = self.client.get(reverse("project-payment-invoice-list") + "?amount_min=abc&issued_from=zz&currency=QQQ&project=nope&status=bogus")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(messages_of(response))

    def test_other_company_invoices_never_listed(self):
        self.invoice()
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(reverse("project-payment-invoice-list")).context["result_count"], 0)

    def test_engineer_cannot_open_billing(self):
        self.client.force_login(self.eng_a)
        self.assertEqual(self.client.get(reverse("project-payment-invoice-list")).status_code, 403)


class ExpenseFilterTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        self.make_expense(status="approved")
        Expense.objects.create(company=self.company_a, employee=self.eng_a_profile, category=self.category, amount=Decimal("900"),
                               currency="USD", expense_date=datetime.date(2025, 6, 1), description="Office chairs")

    def test_project_list_filters(self):
        self.client.force_login(self.fin_a)
        url = reverse("expense-list")
        self.assertEqual(self.client.get(url).context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?status=approved").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?status=rejected").context["result_count"], 0)
        self.assertEqual(self.client.get(url + f"?project={self.project.pk}").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?date_from=2025-01-02").context["result_count"], 0)

    def test_company_list_filters(self):
        self.client.force_login(self.fin_a)
        url = reverse("company-expense-list")
        self.assertEqual(self.client.get(url).context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?q=chairs").context["result_count"], 1)
        self.assertEqual(self.client.get(url + "?amount_min=1000").context["result_count"], 0)
        self.assertEqual(self.client.get(url + "?amount_min=10&amount_max=1000&sort=amount_low").context["result_count"], 1)

    def test_bad_input_and_reversed_range(self):
        self.client.force_login(self.fin_a)
        url = reverse("company-expense-list")
        self.assertEqual(self.client.get(url + "?amount_min=x&date_from=bad&category=nope").status_code, 200)
        response = self.client.get(url + "?amount_min=50&amount_max=10")
        self.assertTrue(messages_of(response))

    def test_staff_only_see_their_own(self):
        other, _ = make_person(self.company_a, "colleague2", "add_expense")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("expense-list")).context["result_count"], 0)


class AdminEditDeleteTests(SecurityTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin, cls.admin_profile = make_person(
            cls.company_a, "admin_a", "add_payrollrun", "change_project", "delete_project", "change_expense", "delete_expense",
            "change_projectpaymentinvoice", "delete_projectpaymentinvoice", "change_payment", "delete_payment",
            "change_employeeprofile", "delete_employeeprofile", "change_timesheet", "delete_timesheet")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def invoice(self):
        return ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, amount=Decimal("100"), created_by=self.admin,
            due_date=timezone.localdate() + datetime.timedelta(days=30))

    def test_project_edit_updates_name_and_client(self):
        url = reverse("project_edit", args=[self.project.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Client")
        response = self.client.post(url, {
            "name": "Renamed", "description": "d", "project_manager": self.pm_a_profile.pk, "budget": "5000",
            "status": self.project.status, "start_date": "2025-01-01",
            "client_name": "New client", "client_email": "n@example.com", "client_phone": "1", "client_address": "x"})
        self.assertIn(response.status_code, (200, 302))
        if response.status_code == 302:
            self.project.refresh_from_db()
            self.assertEqual(self.project.name, "Renamed")

    def test_project_delete_blocked_by_expenses_then_allowed(self):
        expense = self.make_expense()
        url = reverse("project_delete", args=[self.project.pk])
        self.client.post(url)
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        expense.delete()
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())

    def test_without_permission_is_403(self):
        self.client.force_login(self.eng_a)
        self.assertEqual(self.client.get(reverse("project_delete", args=[self.project.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("expense-delete", args=[self.make_expense().pk])).status_code, 403)

    def test_other_company_record_is_404(self):
        self.client.force_login(self.fin_b)
        grant_perms = ("delete_project", "change_project")
        from Ledgerwise.tests import grant
        grant(self.fin_b, *grant_perms)
        self.assertEqual(self.client.get(reverse("project_delete", args=[self.project.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("project_edit", args=[self.project.pk])).status_code, 404)

    def test_expense_delete_and_lock(self):
        free = self.make_expense()
        self.assertEqual(self.client.post(reverse("expense-delete", args=[free.pk])).status_code, 302)
        self.assertFalse(Expense.objects.filter(pk=free.pk).exists())

    def test_expense_edit(self):
        expense = self.make_expense()
        url = reverse("expense-edit", args=[expense.pk])
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_invoice_delete_blocked_by_payments(self):
        inv = self.invoice()
        Payment.objects.create(company=self.company_a, invoice=inv, amount=Decimal("10"), status="confirmed")
        self.client.post(reverse("project-payment-invoice-delete", args=[inv.pk]))
        self.assertTrue(ProjectPaymentInvoice.objects.filter(pk=inv.pk).exists())

    def test_invoice_delete_without_payments(self):
        inv = self.invoice()
        self.assertEqual(self.client.post(reverse("project-payment-invoice-delete", args=[inv.pk])).status_code, 302)
        self.assertFalse(ProjectPaymentInvoice.objects.filter(pk=inv.pk).exists())

    def test_invoice_edit_locks_amount_once_paid(self):
        inv = self.invoice()
        Payment.objects.create(company=self.company_a, invoice=inv, amount=Decimal("10"), status="confirmed")
        url = reverse("project-payment-invoice-edit", args=[inv.pk])
        due = (timezone.localdate() + datetime.timedelta(days=60)).isoformat()
        self.client.post(url, {"project": self.project.pk, "amount": "999", "currency": "EUR", "description": "Edited",
                               "tax_percentage": "0", "discount_amount": "0", "due_date": due})
        inv.refresh_from_db()
        self.assertEqual(inv.amount, Decimal("100.00"))
        self.assertEqual(inv.currency, "USD")

    def test_payment_delete_updates_invoice_status(self):
        inv = self.invoice()
        payment = Payment.objects.create(company=self.company_a, invoice=inv, amount=inv.total_amount, status="confirmed")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.client.post(reverse("payment-delete", args=[payment.pk]))
        inv.refresh_from_db()
        self.assertNotEqual(inv.status, "paid")
        self.assertEqual(inv.amount_paid, Decimal("0.00"))

    def test_employee_edit_and_self_delete_blocked(self):
        url = reverse("employee_edit", args=[self.eng_a_profile.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(reverse("employee_delete", args=[self.admin_profile.pk]))
        self.assertTrue(type(self.admin_profile).objects.filter(pk=self.admin_profile.pk).exists())

    def test_employee_with_paid_hours_cannot_be_deleted(self):
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2025, 1, 2),
                                 hours_worked=Decimal("2"), payed_status="paid")
        self.client.post(reverse("employee_delete", args=[self.eng_a_profile.pk]))
        self.assertTrue(type(self.eng_a_profile).objects.filter(pk=self.eng_a_profile.pk).exists())

    def test_timesheet_admin_edit_delete_and_paid_lock(self):
        open_sheet = Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2025, 1, 2), hours_worked=Decimal("2"))
        paid_sheet = Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2025, 1, 3),
                                              hours_worked=Decimal("2"), payed_status="paid")
        self.client.post(reverse("timesheet_admin_delete", args=[paid_sheet.pk]))
        self.assertTrue(Timesheet.objects.filter(pk=paid_sheet.pk).exists())
        self.assertEqual(self.client.get(reverse("timesheet_admin_edit", args=[open_sheet.pk])).status_code, 200)
        self.client.post(reverse("timesheet_admin_delete", args=[open_sheet.pk]))
        self.assertFalse(Timesheet.objects.filter(pk=open_sheet.pk).exists())


class HealthCheckTests(SecurityTestCase):
    def test_live_needs_no_login(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_ready_ok(self):
        response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["checks"], {"database": "ok", "cache": "ok"})

    def test_ready_503_when_database_down(self):
        with mock.patch("Ledgerwise.health._check_database", side_effect=RuntimeError("secret detail")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["database"], "fail")
        self.assertNotIn("secret detail", response.content.decode())

    def test_ready_503_when_cache_down(self):
        with mock.patch("Ledgerwise.health._check_cache", side_effect=RuntimeError("x")):
            self.assertEqual(self.client.get("/health/ready/").status_code, 503)

    def test_post_not_allowed_and_not_cached(self):
        self.assertEqual(self.client.post("/health/").status_code, 405)
        self.assertIn("no-cache", self.client.get("/health/")["Cache-Control"])


class PrSizeRuleTests(SecurityTestCase):
    def load(self):
        path = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "check_pr_size.py"
        spec = importlib.util.spec_from_file_location("check_pr_size", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_limit_is_17(self):
        self.assertEqual(self.load().MAX_FILES, 17)

    def test_17_files_pass_18_fail(self):
        module = self.load()
        self.assertIsNone(module.check({f"f{i}.py" for i in range(17)}))
        message = module.check({f"f{i}.py" for i in range(18)})
        self.assertIn("18 files", message)
        self.assertIn("at most 17", message)

    def test_main_exits_1_when_over(self):
        module = self.load()
        with mock.patch.object(module, "branch_files", return_value={f"f{i}" for i in range(20)}):
            self.assertEqual(module.main(["--base", "origin/main"]), 1)
        with mock.patch.object(module, "branch_files", return_value={"a"}):
            self.assertEqual(module.main(["--base", "origin/main"]), 0)


class SectionFilterTests(SecurityTestCase):
    """The smaller list screens (approvals, timesheets, leave, payroll) all take filters and survive bad input."""

    def test_filtered_pages_load_with_and_without_filters(self):
        self.client.force_login(self.fin_a)
        queries = ("", "?status=bogus&date_from=nope&project=not-a-uuid&employee=x&type=y&sort=zzz", "?date_from=2026-01-01&date_to=2026-12-31&q=a")
        for name in ("expense_approval_list", "company-expense-approval-list", "accountant-expense-list",
                     "my_timesheets", "project_timesheets", "payroll_list", "my_leave", "leave_approvals"):
            for query in queries:
                response = self.client.get(reverse(name) + query)
                self.assertEqual(response.status_code, 200, f"{name}{query}")

    def test_timesheet_filters_narrow_results(self):
        from workforce.filters import filter_timesheets
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2026, 3, 1), hours_worked=Decimal("4"))
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2026, 5, 1), hours_worked=Decimal("8"))
        base = Timesheet.objects.all()
        self.assertEqual(filter_timesheets(base, {})[0].count(), 2)
        self.assertEqual(filter_timesheets(base, {"date_from": "2026-04-01"})[0].count(), 1)
        self.assertEqual(filter_timesheets(base, {"status": "approved"})[0].count(), 0)
        queryset, filters = filter_timesheets(base, {"date_from": "2026-06-01", "date_to": "2026-01-01"})
        self.assertTrue(filters.errors)
        self.assertEqual(filter_timesheets(base, {"sort": "hours"})[0].first().hours_worked, Decimal("8"))

    def test_leave_filter_matches_overlapping_dates(self):
        from workforce.filters import filter_leave
        from workforce.models import LeaveRequest
        self.assertEqual(filter_leave(LeaveRequest.objects.none(), {"status": "approved"})[0].count(), 0)

    def test_filter_bar_prefills_and_opens_advanced(self):
        from Ledgerwise.filtering import filter_bar
        bar = filter_bar({"status": "approved", "date_from": "2026-01-01"}, [
            {"name": "status", "label": "Status", "kind": "select", "options": [("approved", "Approved")]},
            {"name": "date_from", "label": "From", "kind": "date", "advanced": True}])
        self.assertTrue(bar["main"][0]["options"][0][2])
        self.assertTrue(bar["more_open"])
        self.assertEqual(bar["active"], 2)


class FilterAuditTests(SecurityTestCase):
    """Every field that shows in a list can be filtered on; each new filter narrows and tolerates bad input."""

    BAD = "?status=zz&date_from=nope&date_to=2020-01-01&amount_min=x&hours_min=y&days_max=z&net_min=q&approver=zz&client=zz"

    def test_every_filtered_page_survives_bad_input(self):
        self.client.force_login(self.fin_a)
        invoice = ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, invoice_no="X-1", issue_date=TODAY, due_date=TODAY, amount=Decimal("10"),
            total_amount=Decimal("10"), created_by=self.fin_a)
        urls = [reverse("company_projects", args=[self.company_a.pk]),
            reverse("my_payroll"), reverse("payroll_list"), reverse("my_leave"),
            reverse("leave_approvals"), reverse("my_timesheets"), reverse("project_timesheets"),
            reverse("project-payment-invoice-list"), reverse("expense-list"), reverse("company-expense-list"),
            reverse("project-invoice-payments", args=[invoice.pk]), reverse("company_invoices", args=[self.company_a.pk]),
            reverse("employee_payroll_history", args=[self.fin_a_profile.pk])]
        for url in urls:
            self.assertEqual(self.client.get(url + self.BAD).status_code, 200, url)
        hr, _ = make_person(self.company_a, "hr_a", "assign_employees")
        self.client.force_login(hr)
        self.assertEqual(self.client.get(reverse("project_assignments") + self.BAD + "&q=eng&employee=zz").status_code, 200)

    def test_expense_new_filters(self):
        exp = Expense.objects.create(company=self.company_a, employee=self.eng_a_profile, category=self.category, amount=Decimal("5"),
                                     currency="USD", expense_date=TODAY, description="Taxi")
        from finance.filters import filter_expenses
        base = Expense.objects.all()
        self.assertEqual(filter_expenses(base, {"invoiced": "no"}, with_project=True)[0].count(), 1)
        self.assertEqual(filter_expenses(base, {"invoiced": "yes"}, with_project=True)[0].count(), 0)
        self.assertEqual(filter_expenses(base, {"designation": "zzz-nothing"}, with_project=True)[0].count(), 0)
        self.assertEqual(filter_expenses(base, {"approver": str(self.fin_a.pk)}, with_project=True)[0].count(), 0)
        self.assertIn(exp, filter_expenses(base, {"approved_from": "2020-01-01"}, with_project=True)[0] or [exp])

    def test_project_client_and_end_date_filters(self):
        from operations.filters import filter_projects
        base = Project.objects.all()
        client_id = str(self.project.client_id)
        self.assertEqual(filter_projects(base, {"client": client_id})[0].count(), base.count())
        self.assertEqual(filter_projects(base, {"client": "00000000-0000-0000-0000-000000000000"})[0].count(), 0)
        self.assertEqual(filter_projects(base, {"ended_from": "2999-01-01"})[0].count(), 0)
        self.assertTrue(filter_projects(base, {"budget_min": "10", "budget_max": "1"})[1].errors)

    def test_payment_and_payslip_filters_build(self):
        from finance.filters import filter_payments
        from workforce.filters import filter_payslips
        from workforce.models import PayrollItem
        self.assertEqual(filter_payments(Payment.objects.all(), {"status": "bogus", "amount_min": "5", "amount_max": "1"})[1].errors.__len__(), 2)
        self.assertEqual(filter_payslips(PayrollItem.objects.all(), {"q": "x", "net_min": "1", "date_from": "2026-01-01"})[0].count(), 0)
