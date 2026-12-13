"""Exports and ID columns for timesheets, leave, payroll and pay adjustments."""
from decimal import Decimal

from django.urls import reverse

from Ledgerwise.exports import short_id
from Ledgerwise.tests import SecurityTestCase, make_person

class WorkforceExportTests(SecurityTestCase):
    """Timesheets, leave, payroll and adjustments export and show the ID column with real rows."""

    def setUp(self):
        super().setUp()
        import datetime
        from workforce import leave as rules
        from workforce.models import Allowance, LeaveRequest, LeaveType, PayrollRun, Timesheet
        from workforce.services import generate_payroll
        self.ts = Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2026, 3, 2), hours_worked=Decimal("8"))
        rules.ensure_default_leave_types(self.company_a)
        casual = LeaveType.objects.get(company=self.company_a, name="Casual leave")
        self.leave = LeaveRequest.objects.create(employee=self.eng_a_profile, leave_type=casual,
                                                 start_date=datetime.date(2026, 3, 3), end_date=datetime.date(2026, 3, 3), reason="=SUM(1)")
        self.allowance = Allowance.objects.create(employee=self.eng_a_profile, name="Transport", amount=Decimal("50"))
        self.run = PayrollRun.objects.create(company=self.company_a, period_start=datetime.date(2026, 3, 1),
                                             period_end=datetime.date(2026, 3, 31), created_by=self.fin_a)
        generate_payroll(self.run)

    def csv_of(self, user, url):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode("utf-8-sig")

    def test_timesheet_and_leave_exports(self):
        self.assertIn(str(self.ts.pk), self.csv_of(self.eng_a, reverse("my_timesheets") + "?export=csv"))
        self.assertIn(str(self.leave.pk), self.csv_of(self.eng_a, reverse("my_leave") + "?export=csv"))
        text = self.csv_of(self.eng_a, reverse("my_leave") + "?export=csv")
        self.assertIn("'=SUM(1)", text)

    def test_payroll_exports(self):
        text = self.csv_of(self.fin_a, reverse("payroll_list") + "?export=csv")
        self.assertIn(str(self.run.pk), text)
        detail = self.csv_of(self.fin_a, reverse("payroll_run_detail", args=[self.run.pk]) + "?export=csv")
        self.assertIn("Net pay", detail)
        self.assertEqual(self.client.get(reverse("payroll_run_detail", args=[self.run.pk]) + "?export=xlsx").status_code, 200)
        self.assertTrue(self.client.get(reverse("payroll_run_detail", args=[self.run.pk]) + "?export=pdf").content.startswith(b"%PDF"))
        mine = self.csv_of(self.eng_a, reverse("my_payroll") + "?export=csv")
        self.assertIn("Gross pay", mine)

    def test_other_company_cannot_export_a_payroll_run(self):
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(reverse("payroll_run_detail", args=[self.run.pk]) + "?export=csv").status_code, 404)

    def test_adjustment_exports(self):
        self.assertIn("Transport", self.csv_of(self.fin_a, reverse("adjustments") + "?export=csv"))
        self.assertIn("Per run", self.csv_of(self.fin_a, reverse("adjustments") + "?export=csv&table=recoveries"))

    def test_pages_render_the_id_column_with_data(self):
        self.client.force_login(self.fin_a)
        for name, args, key in (("payroll_list", [], self.run), ("payroll_run_detail", [self.run.pk], None), ("adjustments", [], self.allowance)):
            html = self.client.get(reverse(name, args=args)).content.decode()
            self.assertIn("id-cell", html, name)
            if key is not None:
                self.assertIn(short_id(key.pk), html, name)
        self.client.force_login(self.eng_a)
        for name in ("my_timesheets", "my_leave", "my_payroll"):
            self.assertIn("id-cell", self.client.get(reverse(name)).content.decode(), name)


class ManagerPagesTests(SecurityTestCase):
    def test_project_timesheets_and_leave_approvals_show_ids_and_export(self):
        import datetime
        from workforce import leave as rules
        from workforce.models import LeaveRequest, LeaveType, Timesheet
        ts = Timesheet.objects.create(employee=self.eng_a_profile, project=self.project, date=datetime.date(2026, 3, 2), hours_worked=Decimal("3"))
        rules.ensure_default_leave_types(self.company_a)
        casual = LeaveType.objects.get(company=self.company_a, name="Casual leave")
        leave = LeaveRequest.objects.create(employee=self.eng_a_profile, leave_type=casual, start_date=datetime.date(2026, 3, 3),
                                            end_date=datetime.date(2026, 3, 3))
        self.client.force_login(self.pm_a)
        html = self.client.get(reverse("project_timesheets")).content.decode()
        self.assertIn(short_id(ts.pk), html)
        self.assertIn(str(ts.pk), self.client.get(reverse("project_timesheets") + "?export=csv").content.decode("utf-8-sig"))
        self.client.force_login(self.fin_a)
        page = self.client.get(reverse("leave_approvals"))
        self.assertEqual(page.status_code, 200)
        text = self.client.get(reverse("leave_approvals") + "?export=csv").content.decode("utf-8-sig")
        self.assertIn("Leave type", text)
