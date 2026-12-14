"""Month-end projection on the dashboard: the numbers, company isolation and who may see it."""
import datetime
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase
from finance.models import Payment, ProjectPaymentInvoice

TODAY = datetime.date(2026, 12, 15)


class ProjectionTests(SecurityTestCase):
    def invoice(self, issued, amount, due=None, currency="USD", sent=True, company=None, project=None):
        return ProjectPaymentInvoice.objects.create(
            company=company or self.company_a, project=project or self.project, amount=Decimal(amount), currency=currency,
            issue_date=issued, due_date=due or issued + datetime.timedelta(days=30), invoice_sent=sent,
            status="sent" if sent else "draft", created_by=self.fin_a)

    def pay(self, invoice, amount, day):
        when = timezone.make_aware(datetime.datetime.combine(day, datetime.time(12)))
        return Payment.objects.create(company=invoice.company, invoice=invoice, amount=Decimal(amount), status="confirmed", paid_at=when)

    def project_now(self, company=None):
        company = company or self.company_a
        company.currency = "USD"
        return analytics.month_projection(company, today=TODAY)

    def test_without_history_invoiced_is_only_what_was_issued(self):
        self.invoice(datetime.date(2026, 12, 3), "700")
        result = self.project_now()
        self.assertFalse(result["has_history"])
        self.assertEqual(result["invoiced"], {"low": 700.0, "expected": 700.0, "high": 700.0})

    def test_history_sets_low_expected_high_for_invoicing(self):
        for month, amount in ((9, "1000"), (10, "2000"), (11, "3000")):
            self.invoice(datetime.date(2026, month, 5), amount)
        self.invoice(datetime.date(2026, 12, 3), "500")
        result = self.project_now()
        self.assertEqual(result["invoiced"], {"low": 1000.0, "expected": 2000.0, "high": 3000.0})
        self.assertEqual(result["history_months"], 3)

    def test_issued_so_far_beats_a_lower_run_rate(self):
        for month in (9, 10, 11):
            self.invoice(datetime.date(2026, month, 5), "1000")
        self.invoice(datetime.date(2026, 12, 3), "5000")
        self.assertEqual(self.project_now()["invoiced"], {"low": 5000.0, "expected": 5000.0, "high": 5000.0})

    def test_landed_counts_received_plus_share_of_what_is_due(self):
        paid = self.invoice(datetime.date(2026, 11, 20), "400", due=datetime.date(2026, 12, 5))
        self.pay(paid, "300", datetime.date(2026, 12, 4))
        self.invoice(datetime.date(2026, 11, 25), "1000", due=datetime.date(2026, 12, 28))
        result = self.project_now()
        self.assertEqual(result["landed_so_far"], 300.0)
        # 100 still owed and already late, 1000 due later this month
        self.assertEqual(result["landed"], {"low": 800.0, "expected": 300 + 800 + 20, "high": 300 + 1000 + 40})

    def test_overdue_balance_only_adds_a_small_share(self):
        self.invoice(datetime.date(2026, 10, 1), "1000", due=datetime.date(2026, 11, 1))
        result = self.project_now()
        self.assertEqual(result["overdue_balance"], 1000.0)
        self.assertEqual(result["landed"], {"low": 0.0, "expected": 200.0, "high": 400.0})

    def test_drafts_and_other_currencies_stay_out_of_the_totals(self):
        self.invoice(datetime.date(2026, 12, 2), "900", sent=False)
        self.invoice(datetime.date(2026, 12, 2), "250", currency="GBP")
        result = self.project_now()
        self.assertEqual(result["invoiced"]["expected"], 0.0)
        self.assertEqual(result["other_currencies"], [{"currency": "GBP", "issued": 250.0}])

    def test_other_company_is_not_counted(self):
        self.invoice(datetime.date(2026, 12, 2), "900")
        self.assertEqual(self.project_now(self.company_b)["invoiced"]["expected"], 0.0)


class ProjectionDashboardTests(SecurityTestCase):
    def test_finance_sees_the_panel(self):
        self.login(self.fin_a)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Month-end projection")

    def test_engineer_does_not(self):
        self.login(self.eng_a)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Month-end projection")
