"""The demo history command: it builds a believable company, and touches nothing outside the demo company."""
import datetime
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from finance.models import Expense, Overhead, Payment, PaymentAccount, ProjectPaymentInvoice
from operations.models import Client, Company, Project
from workforce.models import EmployeeProfile, PayrollItem, PayrollRun, Timesheet


def run(*args):
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


class SeedHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        run("seed_demo", "--force")
        cls.other = Company.objects.create(name="Other Co", registration_no="R", tax_id="T", email="o@example.com", phone="1",
                                           address="x", country="US", currency="USD", account_no="1")
        Client.objects.create(company=cls.other, name="Keep me", email="k@example.com", phone="1")
        Project.objects.create(company=cls.other, name="Keep project", budget=Decimal("10"))
        run("seed_history", "--rebuild", "--force")
        cls.company = Company.objects.get(name="Northwind Labs")

    def test_refuses_without_rebuild(self):
        with self.assertRaises(CommandError):
            run("seed_history", "--force")

    def test_refuses_when_debug_is_off(self):
        with self.assertRaises(CommandError):
            run("seed_history", "--rebuild")

    def test_builds_a_company_of_the_planned_size(self):
        c = self.company
        self.assertGreaterEqual(EmployeeProfile.objects.filter(company=c).count(), 28)
        self.assertEqual(Client.objects.filter(company=c).count(), 12)
        self.assertEqual(Project.objects.filter(company=c).count(), 20)
        self.assertGreater(Timesheet.objects.filter(employee__company=c).count(), 3000)
        self.assertGreater(Expense.objects.filter(company=c).count(), 80)
        self.assertEqual(PayrollRun.objects.filter(company=c).count(), 10)
        self.assertGreater(Overhead.objects.filter(company=c).count(), 30)
        self.assertTrue(Overhead.objects.filter(company=c, category="tax").exists())
        self.assertFalse(Overhead.objects.filter(company=c, status="paid", paid_date__gt=datetime.date.today()).exists())
        self.assertGreater(PayrollItem.objects.filter(payroll_run__company=c).count(), 200)

    def test_invoices_cover_every_state_and_currency(self):
        invoices = list(ProjectPaymentInvoice.objects.filter(company=self.company))
        self.assertGreater(len(invoices), 60)
        states = {i.effective_status for i in invoices}
        self.assertTrue({"paid", "overdue", "sent"} <= {str(s) for s in states}, states)
        self.assertTrue(any(0 < i.amount_paid < i.total_amount for i in invoices), "no part-paid invoice")
        self.assertEqual({i.currency for i in invoices}, {"USD", "GBP", "EUR", "AED"})
        self.assertEqual(len({i.invoice_no for i in invoices}), len(invoices))

    def test_money_adds_up_and_nothing_is_in_the_future(self):
        from django.utils import timezone
        now = timezone.now()
        for payment in Payment.objects.filter(company=self.company).select_related("invoice"):
            self.assertLessEqual(payment.paid_at, now)
            self.assertEqual(payment.currency, payment.invoice.currency)
        for invoice in ProjectPaymentInvoice.objects.filter(company=self.company):
            self.assertLessEqual(invoice.amount_paid, invoice.total_amount)
        self.assertFalse(Timesheet.objects.filter(employee__company=self.company, date__gte=timezone.localdate()).exists())

    def test_payments_land_in_the_companys_own_accounts(self):
        accounts = PaymentAccount.objects.filter(company=self.company)
        self.assertGreaterEqual(accounts.count(), 5)
        used = set(Payment.objects.filter(company=self.company).values_list("payment_account__name", flat=True))
        self.assertGreaterEqual(len(used - {None}), 3)
        self.assertEqual(Payment.objects.filter(company=self.company).exclude(payment_account__company=self.company).count(), 0)

    def test_hours_are_paid_through_payroll(self):
        paid = Timesheet.objects.filter(employee__company=self.company, status="approved", payed_status="paid").count()
        unpaid_old = Timesheet.objects.filter(employee__company=self.company, status="approved", payed_status="unpaid",
                                              date__lt=PayrollRun.objects.filter(company=self.company).order_by("-period_end").first().period_end).count()
        self.assertGreater(paid, 2000)
        self.assertEqual(unpaid_old, 0)

    def test_other_companies_are_untouched(self):
        self.assertEqual(Client.objects.filter(company=self.other).count(), 1)
        self.assertEqual(Project.objects.filter(company=self.other).count(), 1)

    def test_same_seed_gives_the_same_company(self):
        before = sorted(ProjectPaymentInvoice.objects.filter(company=self.company).values_list("invoice_no", "total_amount"))
        run("seed_history", "--rebuild", "--force")
        after = sorted(ProjectPaymentInvoice.objects.filter(company=self.company).values_list("invoice_no", "total_amount"))
        self.assertEqual(before, after)
        self.assertEqual(PayrollRun.objects.filter(company=self.company).count(), 10)
