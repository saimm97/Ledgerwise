"""Margin per project and per client."""
import datetime
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase
from finance.models import Expense, Payment, ProjectPaymentInvoice
from operations.models import Client, Project
from workforce.models import Timesheet

DAY = datetime.date(2026, 11, 10)
PERIOD = analytics.resolve_period({"month": "2026-11"})


class MarginByBase(SecurityTestCase):
    def invoice(self, project, amount, company=None):
        company = company or self.company_a
        return ProjectPaymentInvoice.objects.create(
            company=company, project=project, amount=Decimal(amount), currency=company.currency, invoice_sent=True,
            issue_date=DAY, due_date=DAY + datetime.timedelta(days=30), created_by=self.fin_a)

    def sheet(self, project, hours, status="approved", person=None, day=DAY):
        return Timesheet.objects.create(employee=person or self.eng_a_profile, project=project, date=day,
                                        hours_worked=Decimal(hours), status=status)

    def expense(self, project, amount, status="approved"):
        return Expense.objects.create(company=self.company_a, project=project, employee=self.eng_a_profile, category=self.category,
                                      amount=Decimal(amount), currency="USD", expense_date=DAY, status=status)

    def second_project(self):
        return Project.objects.create(company=self.company_a, client=self.project.client, name="Second", budget=Decimal("9000"),
                                      project_manager=self.pm_a_profile)


class ProjectMarginTests(MarginByBase):
    def test_numbers_for_one_project(self):
        invoice = self.invoice(self.project, "1000")
        Payment.objects.create(company=self.company_a, invoice=invoice, amount=Decimal("600"), status="confirmed",
                               paid_at=timezone.make_aware(datetime.datetime.combine(DAY, datetime.time(12))))
        self.expense(self.project, "50")
        self.sheet(self.project, "10")          # fixed salary 1000 a month = 6.25 an hour
        row = analytics.project_margins(self.company_a, PERIOD)[0]
        self.assertEqual((row["invoiced"], row["landed"], row["expenses"], row["labour"], row["hours"]), (1000.0, 600.0, 50.0, 62.5, 10.0))
        self.assertEqual((row["costs"], row["profit"], row["margin"]), (112.5, 887.5, 88.8))

    def test_unapproved_work_and_expenses_are_left_out(self):
        self.invoice(self.project, "100")
        self.sheet(self.project, "8", status="submitted")
        self.expense(self.project, "999", status="submitted")
        row = analytics.project_margins(self.company_a, PERIOD)[0]
        self.assertEqual((row["labour"], row["expenses"]), (0.0, 0.0))

    def test_hourly_person_costs_their_hourly_rate(self):
        self.eng_a_profile.salary_type = "hourly"
        self.eng_a_profile.base_salary = None
        self.eng_a_profile.hourly_rate = Decimal("20")
        self.eng_a_profile.save()
        self.sheet(self.project, "5")
        self.assertEqual(analytics.project_margins(self.company_a, PERIOD)[0]["labour"], 100.0)

    def test_work_outside_the_period_is_ignored(self):
        self.sheet(self.project, "5", day=datetime.date(2026, 9, 1))
        self.assertEqual(analytics.project_margins(self.company_a, PERIOD), [])

    def test_loss_making_project_has_a_negative_margin(self):
        self.invoice(self.project, "10")
        self.expense(self.project, "30")
        row = analytics.project_margins(self.company_a, PERIOD)[0]
        self.assertEqual((row["profit"], row["margin"]), (-20.0, -200.0))

    def test_other_company_sees_nothing(self):
        self.invoice(self.project, "100")
        self.assertEqual(analytics.project_margins(self.company_b, PERIOD), [])


class ClientMarginTests(MarginByBase):
    def test_projects_of_one_client_are_added_up(self):
        other = self.second_project()
        self.invoice(self.project, "1000")
        self.invoice(other, "500")
        self.expense(other, "100")
        rows = analytics.client_margins(self.company_a, PERIOD)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["projects"], rows[0]["invoiced"], rows[0]["expenses"], rows[0]["profit"]), (2, 1500.0, 100.0, 1400.0))
        self.assertEqual(analytics.margin_totals(rows)["profit"], 1400.0)

    def test_two_clients_are_ranked_by_profit(self):
        client = Client.objects.create(company=self.company_a, name="Second client", email="c2@example.com", phone="2")
        other = Project.objects.create(company=self.company_a, client=client, name="Other", budget=Decimal("9000"),
                                       project_manager=self.pm_a_profile)
        self.invoice(self.project, "100")
        self.invoice(other, "900")
        rows = analytics.client_margins(self.company_a, PERIOD)
        self.assertEqual([r["name"] for r in rows], ["Second client", "Client"])


class MarginGroupScreenTests(MarginByBase):
    def test_engineer_and_project_manager_are_refused(self):
        for user in (self.eng_a, self.pm_a):
            self.login(user)
            for name in ("margin-projects", "margin-clients"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403, (user, name))

    def test_finance_sees_own_company_only(self):
        self.invoice(self.project, "1000")
        theirs = Project.objects.create(company=self.company_b, client=Client.objects.create(
            company=self.company_b, name="Beta client", email="b@example.com", phone="3"), name="Beta secret project",
            budget=Decimal("100"), project_manager=self.fin_b_profile)
        self.invoice(theirs, "777", company=self.company_b)
        self.login(self.fin_a)
        body = self.client.get(reverse("margin-projects") + "?month=2026-11").content.decode()
        self.assertIn("Alpha project", body)
        self.assertNotIn("Beta secret project", body)
        self.assertNotIn("777", body)
        self.assertContains(self.client.get(reverse("margin-clients") + "?month=2026-11"), "Client")

    def test_export_and_tab_links(self):
        self.invoice(self.project, "1000")
        self.login(self.fin_a)
        response = self.client.get(reverse("margin-projects") + "?month=2026-11&export=csv")
        self.assertEqual(response.status_code, 200)
        text = response.content.decode()
        self.assertIn("Alpha project", text)
        self.assertIn("Total", text)
        self.assertContains(self.client.get(reverse("margin-report")), reverse("margin-clients"))
