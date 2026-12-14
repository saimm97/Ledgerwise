"""Payment accounts: who may use them, company isolation, and how they flow onto invoices and payments."""
import csv
import datetime
import io
from decimal import Decimal

from django.core import mail
from django.urls import reverse

from Ledgerwise.tests import SecurityTestCase, make_person
from finance.models import Payment, PaymentAccount, PaymentStatus, ProjectPaymentInvoice
from finance.tasks import send_payment_invoice_email


class PaymentAccountBase(SecurityTestCase):
    def setUp(self):
        super().setUp()
        self.wise = PaymentAccount.objects.create(
            company=self.company_a, name="Wise USD", mode="wise", currency="USD", bank_name="Wise",
            account_title="Alpha Ltd", account_number="1234567890", routing_code="WIABC")
        self.other = PaymentAccount.objects.create(company=self.company_b, name="Beta bank", account_number="9999999999")

    def make_invoice(self, **extra):
        return ProjectPaymentInvoice.objects.create(
            company=self.company_a, project=self.project, amount=Decimal("100"), currency="USD", created_by=self.fin_a,
            due_date=datetime.date.today() + datetime.timedelta(days=10), **extra)


class PaymentAccountAccessTests(PaymentAccountBase):
    def test_engineer_cannot_open_the_list_or_add(self):
        self.login(self.eng_a)
        self.assertEqual(self.client.get(reverse("payment-account-list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("payment-account-add")).status_code, 403)

    def test_finance_sees_only_own_company_accounts_masked(self):
        self.login(self.fin_a)
        response = self.client.get(reverse("payment-account-list"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Wise USD", body)
        self.assertNotIn("Beta bank", body)
        self.assertNotIn("1234567890", body)       # full number is never in the list
        self.assertIn("******7890", body)

    def test_add_account_and_duplicate_name_is_rejected(self):
        self.login(self.fin_a)
        data = {"name": "HBL Lahore", "mode": "local_bank", "currency": "PKR", "bank_name": "HBL", "account_title": "Alpha",
                "account_number": "PK36HABB0000001234567702", "routing_code": "", "notes": "", "is_active": "on"}
        self.assertEqual(self.client.post(reverse("payment-account-add"), data).status_code, 302)
        account = PaymentAccount.objects.get(name="HBL Lahore")
        self.assertEqual(account.company_id, self.company_a.pk)       # company comes from the user, not the form
        response = self.client.post(reverse("payment-account-add"), data | {"name": "hbl lahore"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PaymentAccount.objects.filter(company=self.company_a).count(), 2)

    def test_same_name_is_fine_in_another_company(self):
        self.login(self.fin_b)
        data = {"name": "Wise USD", "mode": "wise", "currency": "USD", "is_active": "on"}
        self.assertEqual(self.client.post(reverse("payment-account-add"), data).status_code, 302)

    def test_edit_needs_change_permission_and_other_company_is_404(self):
        self.login(self.fin_a)
        self.assertEqual(self.client.get(reverse("payment-account-edit", args=[self.wise.pk])).status_code, 403)
        admin_a, _ = make_person(self.company_a, "admin_a", "add_payrollrun", "change_paymentaccount", "delete_paymentaccount")
        self.login(admin_a)
        response = self.client.get(reverse("payment-account-edit", args=[self.wise.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("1234567890", response.content.decode())       # the editor sees the full number
        self.assertEqual(self.client.get(reverse("payment-account-edit", args=[self.other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("payment-account-delete", args=[self.other.pk])).status_code, 404)

    def test_used_account_cannot_be_deleted(self):
        self.make_invoice(payment_account=self.wise)
        admin_a, _ = make_person(self.company_a, "admin_a", "add_payrollrun", "delete_paymentaccount")
        self.login(admin_a)
        self.client.post(reverse("payment-account-delete", args=[self.wise.pk]))
        self.assertTrue(PaymentAccount.objects.filter(pk=self.wise.pk).exists())
        unused = PaymentAccount.objects.create(company=self.company_a, name="Spare")
        self.client.post(reverse("payment-account-delete", args=[unused.pk]))
        self.assertFalse(PaymentAccount.objects.filter(pk=unused.pk).exists())

    def test_filters_and_export(self):
        PaymentAccount.objects.create(company=self.company_a, name="Old Payoneer", mode="payoneer", is_active=False)
        self.login(self.fin_a)
        url = reverse("payment-account-list")
        self.assertEqual(self.client.get(url, {"mode": "payoneer"}).context["result_count"], 1)
        self.assertEqual(self.client.get(url, {"active": "yes"}).context["result_count"], 1)
        response = self.client.get(url + "?export=csv")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "S.No")
        self.assertEqual(rows[1][0], "1")
        self.assertNotIn("1234567890", response.content.decode("utf-8-sig"))      # the export is masked too
        self.assertEqual(self.client.get(url + "?export=xlsx").status_code, 200)


class PaymentAccountInvoiceTests(PaymentAccountBase):
    def test_invoice_form_offers_only_active_accounts_of_own_company(self):
        PaymentAccount.objects.create(company=self.company_a, name="Closed", is_active=False)
        self.login(self.fin_a)
        form = self.client.get(reverse("project-payment-invoice-add")).context["form"]
        names = set(form.fields["payment_account"].queryset.values_list("name", flat=True))
        self.assertEqual(names, {"Wise USD"})

    def test_cannot_pick_another_companys_account(self):
        self.login(self.fin_a)
        data = {"project": self.project.pk, "amount": "50", "currency": "USD", "payment_account": self.other.pk,
                "description": "x", "tax_percentage": "0", "discount_amount": "0",
                "due_date": (datetime.date.today() + datetime.timedelta(days=5)).isoformat()}
        response = self.client.post(reverse("project-payment-invoice-add"), data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProjectPaymentInvoice.objects.count(), 0)

    def test_invoice_without_an_account_still_works(self):
        invoice = self.make_invoice()
        self.assertIsNone(invoice.payment_account)

    def test_email_shows_how_to_pay(self):
        invoice = self.make_invoice(payment_account=self.wise)
        send_payment_invoice_email(str(invoice.pk))
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn("How to pay", html)
        self.assertIn("1234567890", html)
        self.assertIn("WIABC", html)

    def test_email_without_account_has_no_pay_block(self):
        invoice = self.make_invoice()
        send_payment_invoice_email(str(invoice.pk))
        self.assertNotIn("How to pay", mail.outbox[-1].alternatives[0][0])

    def test_payment_lands_in_the_invoice_account_by_default(self):
        invoice = self.make_invoice(payment_account=self.wise)
        payment = Payment.objects.create(company=self.company_a, invoice=invoice, amount=Decimal("40"), status=PaymentStatus.CONFIRMED)
        self.assertEqual(payment.payment_account_id, self.wise.pk)

    def test_payment_form_records_a_different_account(self):
        other_account = PaymentAccount.objects.create(company=self.company_a, name="Payoneer", mode="payoneer")
        invoice = self.make_invoice(payment_account=self.wise)
        self.login(self.fin_a)
        response = self.client.post(reverse("project-payment-add", args=[invoice.pk]), {
            "amount": "25", "payment_method": "bank_transfer", "payment_account": other_account.pk, "status": "confirmed"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects.get().payment_account_id, other_account.pk)

    def test_payment_form_rejects_another_companys_account(self):
        invoice = self.make_invoice()
        self.login(self.fin_a)
        response = self.client.post(reverse("project-payment-add", args=[invoice.pk]), {
            "amount": "25", "payment_method": "bank_transfer", "payment_account": self.other.pk, "status": "confirmed"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)

    def test_billing_list_and_export_show_the_account(self):
        self.make_invoice(payment_account=self.wise)
        self.login(self.fin_a)
        self.assertIn("Pay to: Wise USD", self.client.get(reverse("project-payment-invoice-list")).content.decode())
        csv_text = self.client.get(reverse("project-payment-invoice-list") + "?export=csv").content.decode("utf-8-sig")
        self.assertIn("Wise USD", csv_text)
