import datetime
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from Ledgerwise import analytics
from Ledgerwise.tests import SecurityTestCase
from finance.models import Expense
from workforce.models import Timesheet


class ChartDataTests(SecurityTestCase):
    def test_months_end_with_this_month_and_cross_the_year(self):
        months = analytics.month_starts(4, today=datetime.date(2026, 2, 15))
        self.assertEqual(months, [datetime.date(2025, 11, 1), datetime.date(2025, 12, 1),
                                  datetime.date(2026, 1, 1), datetime.date(2026, 2, 1)])

    def test_hours_and_spend_are_totalled_per_month(self):
        today = timezone.localdate()
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=today, hours_worked=Decimal("3"))
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=today, hours_worked=Decimal("2.5"))
        hours = analytics.hours_by_month(Timesheet.objects.filter(project=self.project))
        self.assertEqual(hours["hours"][-1], 5.5)
        Expense.objects.create(company=self.company_a, project=self.project, employee=self.eng_a_profile,
                               category=self.category, amount=Decimal("40"), expense_date=today, status="approved")
        Expense.objects.create(company=self.company_a, project=self.project, employee=self.eng_a_profile,
                               category=self.category, amount=Decimal("99"), expense_date=today, status="submitted")
        spend = analytics.project_spend(self.project)
        self.assertEqual(spend["spent"][-1], 40.0)
        cats = analytics.expense_by_category(Expense.objects.filter(project=self.project))
        self.assertEqual(cats["values"], [40.0])

    def test_dashboard_money_charts_only_for_finance_people(self):
        self.client.force_login(self.fin_a)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "chart-cashflow")
        self.client.force_login(self.eng_a)
        page = self.client.get(reverse("dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "chart-cashflow")
        self.assertNotContains(page, "chart-budget")

    def test_other_company_figures_are_not_counted(self):
        today = timezone.localdate()
        Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=today, hours_worked=Decimal("4"))
        flow = analytics.company_cashflow(self.company_b)
        self.assertEqual(sum(flow["expenses"]), 0)
        hours = analytics.hours_by_month(Timesheet.objects.filter(project__company=self.company_b))
        self.assertEqual(sum(hours["hours"]), 0)
