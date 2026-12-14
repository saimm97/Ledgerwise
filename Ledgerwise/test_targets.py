"""Monthly targets, landed tracking and shortfall alerts."""
import datetime
from decimal import Decimal

from django.core import mail
from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase
from finance.models import MonthlyTarget, Payment, ProjectPaymentInvoice, ShortfallAlert
from finance.tasks import run_shortfall_check

OCT = datetime.date(2026, 10, 1)
AFTER_CLOSE = datetime.date(2026, 11, 10)


class TargetBase(SecurityTestCase):
    def target(self, month=OCT, amount="1000", company=None):
        return MonthlyTarget.objects.create(company=company or self.company_a, month=month, amount=Decimal(amount), created_by=self.fin_a)

    def land(self, amount, day=datetime.date(2026, 10, 10), company=None):
        company = company or self.company_a
        invoice = ProjectPaymentInvoice.objects.create(
            company=company, project=self.project, amount=Decimal(amount), currency=company.currency, invoice_sent=True,
            issue_date=day, due_date=day + datetime.timedelta(days=30), created_by=self.fin_a)
        when = timezone.make_aware(datetime.datetime.combine(day, datetime.time(12)))
        return Payment.objects.create(company=company, invoice=invoice, amount=Decimal(amount), status="confirmed", paid_at=when)


class TotalsTests(TargetBase):
    def test_invoiced_and_landed_are_tracked_separately(self):
        self.land("600")
        ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, amount=Decimal("400"), currency=self.company_a.currency, invoice_sent=True,
            issue_date=datetime.date(2026, 10, 20), due_date=datetime.date(2026, 12, 1), created_by=self.fin_a)
        totals = analytics.monthly_totals(self.company_a, [OCT])[OCT]
        self.assertEqual(totals, {"invoiced": 1000.0, "landed": 600.0})

    def test_month_closes_after_the_grace_days(self):
        self.assertFalse(analytics.month_is_closed(OCT, datetime.date(2026, 11, 3)))
        self.assertTrue(analytics.month_is_closed(OCT, datetime.date(2026, 11, 4)))


class ShortfallCheckTests(TargetBase):
    def test_short_month_raises_one_alert_and_one_email(self):
        self.target()
        self.land("600")
        created = run_shortfall_check(AFTER_CLOSE)
        self.assertEqual(len(created), 1)
        alert = ShortfallAlert.objects.get()
        self.assertEqual((alert.shortfall, alert.landed_amount, alert.status), (Decimal("400.00"), Decimal("600.00"), "open"))
        self.assertIsNotNone(alert.notified_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("fin_a@example.com", mail.outbox[0].to)
        self.assertNotIn("eng_a@example.com", mail.outbox[0].to)
        self.assertEqual(run_shortfall_check(AFTER_CLOSE), [])
        self.assertEqual(ShortfallAlert.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_small_gap_is_ignored(self):
        self.target()
        self.land("960")
        self.assertEqual(run_shortfall_check(AFTER_CLOSE), [])

    def test_open_month_is_not_checked(self):
        self.target()
        self.land("100")
        self.assertEqual(run_shortfall_check(datetime.date(2026, 11, 2)), [])

    def test_other_company_is_not_alerted(self):
        self.target(company=self.company_b)
        run_shortfall_check(AFTER_CLOSE)
        alert = ShortfallAlert.objects.get()
        self.assertEqual(alert.company, self.company_b)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["fin_b@example.com"])


class TargetScreenTests(TargetBase):
    def test_engineer_is_refused(self):
        self.login(self.eng_a)
        for name in ("target-list", "target-add", "shortfall-alert-list"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_finance_adds_a_target_for_a_month(self):
        self.login(self.fin_a)
        response = self.client.post(reverse("target-add"), {"month": "2026-12", "amount": "5000", "notes": "Q4 push"})
        self.assertEqual(response.status_code, 302)
        target = MonthlyTarget.objects.get()
        self.assertEqual((target.month, target.amount, target.company), (datetime.date(2026, 12, 1), Decimal("5000"), self.company_a))
        self.assertEqual(target.currency, self.company_a.currency)

    def test_second_target_for_a_month_is_refused(self):
        self.target(datetime.date(2026, 12, 1))
        self.login(self.fin_a)
        response = self.client.post(reverse("target-add"), {"month": "2026-12", "amount": "100"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MonthlyTarget.objects.count(), 1)

    def test_list_shows_landed_and_is_company_scoped(self):
        self.target()
        self.land("600")
        self.target(company=self.company_b, amount="777")
        self.login(self.fin_a)
        body = self.client.get(reverse("target-list")).content.decode()
        self.assertIn("October 2026", body)
        self.assertNotIn("777", body)

    def test_other_companys_target_is_404(self):
        theirs = self.target(company=self.company_b)
        self.login(self.fin_a)
        self.assertEqual(self.client.get(reverse("target-edit", args=[theirs.pk])).status_code, 404)

    def test_finance_explains_an_alert(self):
        self.target()
        self.land("600")
        run_shortfall_check(AFTER_CLOSE)
        alert = ShortfallAlert.objects.get()
        self.login(self.fin_a)
        response = self.client.post(reverse("shortfall-alert-edit", args=[alert.pk]), {"status": "explained", "note": "Client X paid late"})
        self.assertEqual(response.status_code, 302)
        alert.refresh_from_db()
        self.assertEqual((alert.status, alert.note, alert.updated_by), ("explained", "Client X paid late", self.fin_a))
        bad = self.client.post(reverse("shortfall-alert-edit", args=[alert.pk]), {"status": "bogus", "note": ""})
        self.assertEqual(bad.status_code, 200)

    def test_other_companys_alert_is_404(self):
        self.target(company=self.company_b)
        run_shortfall_check(AFTER_CLOSE)
        theirs = ShortfallAlert.objects.get()
        self.login(self.fin_a)
        self.assertEqual(self.client.get(reverse("shortfall-alert-edit", args=[theirs.pk])).status_code, 404)

    def test_month_with_no_payments_at_all_still_raises_an_alert(self):
        self.target()
        run_shortfall_check(AFTER_CLOSE)
        alert = ShortfallAlert.objects.get()
        self.assertEqual((alert.landed_amount, alert.shortfall), (Decimal("0"), Decimal("1000.00")))

    def test_alert_list_filters_by_status(self):
        self.target()
        run_shortfall_check(AFTER_CLOSE)
        self.login(self.fin_a)
        self.assertContains(self.client.get(reverse("shortfall-alert-list") + "?status=open"), "October 2026")
        self.assertNotContains(self.client.get(reverse("shortfall-alert-list") + "?status=resolved"), "October 2026")


class ProjectionTargetTests(TargetBase):
    def test_projection_compares_with_the_target(self):
        today = datetime.date(2026, 12, 15)
        self.target(datetime.date(2026, 12, 1), "1000")
        self.land("300", day=datetime.date(2026, 12, 4))
        result = analytics.month_projection(self.company_a, today=today)
        self.assertEqual(result["target"]["amount"], 1000.0)
        self.assertEqual(result["target"]["gap"], -700.0)

    def test_projection_without_a_target(self):
        self.assertIsNone(analytics.month_projection(self.company_a, today=datetime.date(2026, 12, 15))["target"])
