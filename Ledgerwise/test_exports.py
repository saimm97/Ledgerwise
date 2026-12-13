"""CSV / Excel / PDF exports and the ID column."""
import csv
import io
from decimal import Decimal

from django.urls import reverse

from Ledgerwise.exports import Column, export_response, safe_text
from Ledgerwise.tests import SecurityTestCase, make_person
from finance.models import Expense


class ExportHelperTests(SecurityTestCase):
    def test_formula_cells_are_neutralised(self):
        for evil in ("=1+1", "+cmd", "-2", "@SUM(A1)", "\tx"):
            self.assertTrue(safe_text(evil).startswith("'"), evil)
        self.assertEqual(safe_text("plain"), "plain")
        self.assertEqual(safe_text(None), "")

    def test_each_format_builds(self):
        class Row:
            pk = "3f2a91bc-1111-2222-3333-444455556666"
            name = "=HYPERLINK(\"x\")"
            amount = Decimal("12.5")
        columns = [Column("S.No", "pk", "serial"), Column("Name", "name"), Column("Amount", "amount", "money")]
        csv_response = export_response("csv", title="T", columns=columns, rows=[Row()], name="t")
        text = csv_response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ["S.No", "Name", "Amount"])
        self.assertEqual(rows[1][0], "1")
        self.assertTrue(rows[1][1].startswith("'="))
        self.assertEqual(rows[1][2], "12.50")
        self.assertIn(".csv", csv_response["Content-Disposition"])
        xlsx = export_response("xlsx", title="T", columns=columns, rows=[Row()], name="t")
        from openpyxl import load_workbook
        sheet = load_workbook(io.BytesIO(xlsx.content)).active
        self.assertEqual([c.value for c in sheet[1]], ["S.No", "Name", "Amount"])
        self.assertEqual(sheet["A2"].value, 1)
        self.assertTrue(str(sheet["B2"].value).startswith("'="))
        pdf = export_response("pdf", title="T", columns=columns, rows=[Row()], name="t", params={"q": "x"})
        self.assertTrue(pdf.content.startswith(b"%PDF"))


class ExportViewTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        self.mine = self.make_expense(description="=cmd|' /C calc'!A0", status="approved")
        # A different company's expense must never leak into an export.
        from finance.models import ExpenseCategory
        from operations.models import Project, Client
        cat = ExpenseCategory.objects.create(company=self.company_b, name="Other")
        client = Client.objects.create(company=self.company_b, name="CB", email="b@example.com", phone="1")
        proj = Project.objects.create(company=self.company_b, client=client, name="Beta project", budget=Decimal("10"))
        Expense.objects.create(company=self.company_b, project=proj, employee=self.fin_b_profile, category=cat, amount=Decimal("9"),
                               currency="USD", expense_date=self.mine.expense_date, description="beta secret")

    def test_project_expense_export_in_all_formats(self):
        self.client.force_login(self.fin_a)
        url = reverse("expense-list")
        response = self.client.get(url + "?export=csv")
        self.assertEqual(response.status_code, 200)
        text = response.content.decode("utf-8-sig")
        self.assertIn("S.No", text)
        self.assertNotIn("beta secret", text)
        self.assertIn("'=cmd", text)
        self.assertEqual(self.client.get(url + "?export=xlsx").status_code, 200)
        self.assertTrue(self.client.get(url + "?export=pdf").content.startswith(b"%PDF"))

    def test_export_respects_filters(self):
        self.client.force_login(self.fin_a)
        url = reverse("expense-list")
        text = self.client.get(url + "?export=csv&status=rejected").content.decode("utf-8-sig")
        self.assertNotIn("=cmd", text)

    def test_unknown_format_gives_the_normal_page(self):
        self.client.force_login(self.fin_a)
        response = self.client.get(reverse("expense-list") + "?export=exe")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response["Content-Type"])

    def test_export_needs_the_same_permission_as_the_page(self):
        self.client.force_login(self.eng_a)
        self.assertEqual(self.client.get(reverse("company-expense-approval-list") + "?export=csv").status_code, 403)
        self.client.logout()
        response = self.client.get(reverse("company-expense-list") + "?export=csv")
        self.assertEqual(response.status_code, 302)

    def test_serial_number_column_and_export_menu_show_on_pages(self):
        self.client.force_login(self.fin_a)
        html = self.client.get(reverse("expense-list")).content.decode()
        self.assertIn("<th>S.No</th>", html)
        self.assertRegex(html, r'<td class="id-cell">1</td>')

        self.assertIn("export=csv", html)

    def test_other_company_invoice_export_is_not_found(self):
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(reverse("company_invoices", args=[self.company_a.pk]) + "?export=csv").status_code, 404)


class SerialNumberTests(SecurityTestCase):
    def test_serial_numbers_continue_across_pages_and_in_exports(self):
        for _ in range(26):
            self.make_expense()
        self.client.force_login(self.fin_a)
        url = reverse("expense-list")
        first = self.client.get(url).content.decode()
        second = self.client.get(url + "?page=2").content.decode()
        self.assertIn('<td class="id-cell">25</td>', first)
        self.assertNotIn('<td class="id-cell">26</td>', first)
        self.assertIn('<td class="id-cell">26</td>', second)
        rows = list(csv.reader(io.StringIO(self.client.get(url + "?export=csv").content.decode("utf-8-sig"))))
        self.assertEqual([r[0] for r in rows[1:4]], ["1", "2", "3"])
        self.assertEqual(rows[-1][0], "26")
