"""Company overheads (rent, software, tax), recurring costs, and the margin report."""
import datetime
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase
from finance.models import Expense, Overhead, Payment, ProjectPaymentInvoice, add_months
from workforce.models import PayrollItem, PayrollRun


class OverheadBase(SecurityTestCase):
    def overhead(self, **extra):
        data = dict(company=self.company_a, category="rent", title="Office rent", amount=Decimal("500"),
                    due_date=datetime.date(2026, 11, 5), created_by=self.fin_a)
        data.update(extra)
        return Overhead.objects.create(**data)


class OverheadModelTests(OverheadBase):
    def test_one_off_cost_creates_nothing_when_paid(self):
        cost = self.overhead()
        self.assertIsNone(cost.mark_paid(datetime.date(2026, 11, 6)))
        cost.refresh_from_db()
        self.assertEqual((cost.status, cost.paid_date), ("paid", datetime.date(2026, 11, 6)))
        self.assertEqual(Overhead.objects.count(), 1)

    def test_repeating_cost_creates_the_next_one_once(self):
        cost = self.overhead(recurrence="monthly", due_date=datetime.date(2026, 1, 31))
        following = cost.mark_paid()
        self.assertEqual(following.due_date, datetime.date(2026, 2, 28))
        self.assertEqual((following.status, following.recurrence, following.amount), ("due", "monthly", Decimal("500.00")))
        cost.mark_paid()
        self.assertEqual(Overhead.objects.count(), 2)

    def test_yearly_and_quarterly_steps(self):
        self.assertEqual(add_months(datetime.date(2026, 11, 15), 12), datetime.date(2027, 11, 15))
        self.assertEqual(add_months(datetime.date(2026, 11, 15), 3), datetime.date(2027, 2, 15))

    def test_overdue_only_while_unpaid(self):
        cost = self.overhead(due_date=timezone.localdate() - datetime.timedelta(days=2))
        self.assertTrue(cost.is_overdue)
        cost.mark_paid()
        self.assertFalse(cost.is_overdue)

    def test_currency_defaults_to_the_company(self):
        self.assertEqual(self.overhead().currency, self.company_a.currency)


class OverheadScreenTests(OverheadBase):
    def test_engineer_is_refused(self):
        self.login(self.eng_a)
        for name in ("overhead-list", "overhead-add", "margin-report"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_finance_adds_a_cost(self):
        self.login(self.fin_a)
        response = self.client.post(reverse("overhead-add"), {
            "category": "software", "title": "Hosting", "amount": "99.50", "due_date": "2026-12-20", "recurrence": "monthly", "notes": ""})
        self.assertEqual(response.status_code, 302)
        cost = Overhead.objects.get()
        self.assertEqual((cost.company, cost.amount, cost.recurrence, cost.created_by), (self.company_a, Decimal("99.50"), "monthly", self.fin_a))

    def test_zero_amount_is_refused(self):
        self.login(self.fin_a)
        response = self.client.post(reverse("overhead-add"), {
            "category": "rent", "title": "x", "amount": "0", "due_date": "2026-12-20", "recurrence": "once"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Overhead.objects.count(), 0)

    def test_list_is_company_scoped_and_filters(self):
        self.overhead(title="Alpha rent")
        self.overhead(title="Beta rent", company=self.company_b)
        self.overhead(title="Alpha tax", category="tax")
        self.login(self.fin_a)
        body = self.client.get(reverse("overhead-list")).content.decode()
        self.assertIn("Alpha rent", body)
        self.assertNotIn("Beta rent", body)
        only_tax = self.client.get(reverse("overhead-list") + "?category=tax").content.decode()
        self.assertIn("Alpha tax", only_tax)
        self.assertNotIn("Alpha rent", only_tax)

    def test_mark_paid_by_post_only_and_company_scoped(self):
        mine = self.overhead(recurrence="monthly")
        theirs = self.overhead(company=self.company_b)
        self.login(self.fin_a)
        self.assertEqual(self.client.get(reverse("overhead-paid", args=[mine.pk])).status_code, 405)
        self.assertEqual(self.client.post(reverse("overhead-paid", args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("overhead-paid", args=[mine.pk])).status_code, 302)
        mine.refresh_from_db()
        self.assertEqual(mine.status, "paid")
        self.assertEqual(Overhead.objects.filter(company=self.company_a).count(), 2)

    def test_other_companys_cost_cannot_be_edited(self):
        theirs = self.overhead(company=self.company_b)
        self.login(self.fin_a)
        self.assertEqual(self.client.get(reverse("overhead-edit", args=[theirs.pk])).status_code, 404)


class MarginTests(OverheadBase):
    NOV = datetime.date(2026, 11, 1)

    def setUp(self):
        super().setUp()
        invoice = ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, amount=Decimal("1000"), currency=self.company_a.currency, invoice_sent=True,
            issue_date=datetime.date(2026, 11, 3), due_date=datetime.date(2026, 12, 3), created_by=self.fin_a)
        Payment.objects.create(company=self.company_a, invoice=invoice, amount=Decimal("600"), status="confirmed",
                               paid_at=timezone.make_aware(datetime.datetime(2026, 11, 10, 12)))
        Expense.objects.create(company=self.company_a, project=self.project, employee=self.eng_a_profile, category=self.category,
                               amount=Decimal("50"), currency="USD", expense_date=datetime.date(2026, 11, 4), status="approved")
        Expense.objects.create(company=self.company_a, project=None, employee=self.eng_a_profile, category=self.category,
                               amount=Decimal("30"), currency="USD", expense_date=datetime.date(2026, 11, 5), status="approved")
        Expense.objects.create(company=self.company_a, project=self.project, employee=self.eng_a_profile, category=self.category,
                               amount=Decimal("999"), currency="USD", expense_date=datetime.date(2026, 11, 6), status="submitted")
        self.overhead(amount=Decimal("120"), due_date=datetime.date(2026, 11, 9))
        run = PayrollRun.objects.create(company=self.company_a, period_start=self.NOV, period_end=datetime.date(2026, 11, 30), status="completed", created_by=self.fin_a)
        PayrollItem.objects.create(payroll_run=run, employee=self.eng_a_profile, gross_pay=Decimal("200"), deductions=0, net_pay=Decimal("200"))

    def month(self, company=None):
        period = analytics.resolve_period({"month": "2026-11"})
        data = analytics.monthly_margins(company or self.company_a, period=period)
        return data["rows"][0], data

    def test_costs_profit_and_margin(self):
        row, data = self.month()
        self.assertEqual((row["invoiced"], row["landed"]), (1000.0, 600.0))
        self.assertEqual((row["project_expenses"], row["staff_claims"], row["overheads"], row["payroll"]), (50.0, 30.0, 120.0, 200.0))
        self.assertEqual((row["costs"], row["profit"], row["margin"]), (400.0, 600.0, 60.0))
        self.assertEqual(data["total"]["profit"], 600.0)

    def test_other_company_sees_none_of_it(self):
        row, _ = self.month(self.company_b)
        self.assertEqual((row["invoiced"], row["costs"], row["margin"]), (0.0, 0.0, None))

    def test_unpaid_overhead_still_counts_in_its_due_month(self):
        self.overhead(title="Tax", category="tax", amount=Decimal("80"), due_date=datetime.date(2026, 11, 28))
        row, _ = self.month()
        self.assertEqual(row["overheads"], 200.0)

    def test_overhead_chart_by_category(self):
        self.overhead(title="Tax", category="tax", amount=Decimal("80"), due_date=datetime.date(2026, 11, 28))
        data = analytics.overhead_by_category(self.company_a, period=analytics.resolve_period({"month": "2026-11"}))
        self.assertEqual(dict(zip(data["labels"], data["values"])), {"Rent and office": 120.0, "Tax": 80.0})

    def test_report_page_export_and_dashboard_chart(self):
        self.login(self.fin_a)
        page = self.client.get(reverse("margin-report") + "?month=2026-11")
        self.assertContains(page, "Margins")
        csv_response = self.client.get(reverse("margin-report") + "?month=2026-11&export=csv")
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn("Invoiced", csv_response.content.decode())
        self.assertContains(self.client.get(reverse("dashboard")), "chart-margin")
