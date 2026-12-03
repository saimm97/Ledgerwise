import datetime
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from Ledgerwise.test_payroll import MARCH, PayrollTestCase
from Ledgerwise.tests import SecurityTestCase
from workforce import leave as rules
from workforce.models import (
    EmployeeProfile, Holiday, LeaveQuotaOverride, LeaveRequest, LeaveType, PayrollRun, Timesheet,
)
from workforce.services import generate_payroll

D = datetime.date


class LeaveTestCase(SecurityTestCase):
    def setUp(self):
        super().setUp()
        rules.ensure_default_leave_types(self.company_a)
        rules.ensure_default_leave_types(self.company_b)
        self.casual = LeaveType.objects.get(company=self.company_a, name="Casual leave")
        self.unpaid = LeaveType.objects.get(company=self.company_a, name="Unpaid leave")
        self.emp = self.eng_a_profile

    def ask(self, start, end, leave_type=None, half=False, employee=None):
        return LeaveRequest.objects.create(
            employee=employee or self.emp, leave_type=leave_type or self.casual,
            start_date=start, end_date=end, half_day=half)


class DayCountingTests(LeaveTestCase):
    def test_weekends_holidays_and_half_days(self):
        # Monday 3 March to Friday 7 March 2025
        self.assertEqual(rules.count_leave_days(self.company_a, D(2025, 3, 3), D(2025, 3, 7)), Decimal("5"))
        self.assertEqual(rules.count_leave_days(self.company_a, D(2025, 3, 1), D(2025, 3, 9)), Decimal("5"))
        Holiday.objects.create(company=self.company_a, date=D(2025, 3, 5), name="Mid-week holiday")
        self.assertEqual(rules.count_leave_days(self.company_a, D(2025, 3, 3), D(2025, 3, 7)), Decimal("4"))
        self.assertEqual(rules.count_leave_days(self.company_a, D(2025, 3, 3), D(2025, 3, 3), half_day=True),
                         Decimal("0.5"))

    def test_weekend_only_request_is_refused(self):
        with self.assertRaises(ValidationError):
            self.ask(D(2025, 3, 8), D(2025, 3, 9))

    def test_request_cannot_cross_years_or_overlap(self):
        with self.assertRaises(ValidationError):
            self.ask(D(2025, 12, 29), D(2026, 1, 2))
        self.ask(D(2025, 3, 3), D(2025, 3, 4))
        with self.assertRaises(ValidationError):
            self.ask(D(2025, 3, 4), D(2025, 3, 6))


class QuotaTests(LeaveTestCase):
    def test_default_quotas(self):
        got = {t.name: t.annual_quota for t in LeaveType.objects.filter(company=self.company_a)}
        self.assertEqual(got, {"Casual leave": Decimal("10.0"), "Sick leave": Decimal("8.0"),
                               "Annual leave": Decimal("14.0"), "Unpaid leave": None})

    def test_new_joiner_gets_a_share_of_the_year(self):
        self.emp.joining_date = D(2025, 7, 1)
        self.emp.save()
        self.assertEqual(rules.quota_for(self.emp, self.casual, 2025), Decimal("5.0"))  # 10 x 6/12

    def test_override_wins(self):
        LeaveQuotaOverride.objects.create(employee=self.emp, leave_type=self.casual, year=2025, days=Decimal("12"))
        self.assertEqual(rules.quota_for(self.emp, self.casual, 2025), Decimal("12"))

    def test_carry_forward_adds_last_years_unused_days(self):
        self.casual.carry_forward = True
        self.casual.save()
        leave = self.ask(D(2024, 5, 6), D(2024, 5, 9))  # 4 days in 2024
        rules.decide(leave.pk, self.fin_a, True)
        self.assertEqual(rules.quota_for(self.emp, self.casual, 2025), Decimal("16.0"))  # 10 + (10 - 4)

    def test_no_carry_forward_by_default(self):
        self.assertEqual(rules.quota_for(self.emp, self.casual, 2025), Decimal("10.0"))

    def test_cannot_ask_for_more_than_is_left(self):
        self.ask(D(2025, 3, 3), D(2025, 3, 14))  # 10 working days, pending
        with self.assertRaises(ValidationError):
            from workforce.forms import LeaveRequestForm
            form = LeaveRequestForm({"leave_type": self.casual.pk, "start_date": "2025-04-01",
                                     "end_date": "2025-04-01", "reason": ""}, profile=self.emp)
            self.assertFalse(form.is_valid())
            raise ValidationError(form.errors.as_text())

    def test_unpaid_leave_has_no_limit(self):
        self.ask(D(2025, 3, 3), D(2025, 3, 28), leave_type=self.unpaid)  # 20 days
        self.assertIsNone(rules.balance(self.emp, self.unpaid, 2025)["left"])


class ApprovalTests(LeaveTestCase):
    def test_finance_and_project_manager_can_approve(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4))
        self.assertTrue(rules.can_decide(self.fin_a, leave))
        self.assertTrue(rules.can_decide(self.pm_a, leave))

    def test_nobody_decides_their_own_leave_or_across_companies(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4), employee=self.fin_a_profile)
        self.assertFalse(rules.can_decide(self.fin_a, leave))
        self.assertFalse(rules.can_decide(self.fin_b, self.ask(D(2025, 3, 10), D(2025, 3, 10))))
        self.assertFalse(rules.can_decide(self.eng_a, self.ask(D(2025, 3, 11), D(2025, 3, 11), employee=self.pm_a_profile)))

    def test_approval_refused_when_it_would_go_over_the_quota(self):
        first = self.ask(D(2025, 3, 3), D(2025, 3, 14))  # 10 days: the whole casual quota
        later = self.ask(D(2025, 4, 1), D(2025, 4, 1))
        rules.decide(first.pk, self.fin_a, True)
        with self.assertRaises(ValidationError):
            rules.decide(later.pk, self.fin_a, True)

    def test_decision_is_final_and_balance_checked_on_approval(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4))
        rules.decide(leave.pk, self.fin_a, True)
        with self.assertRaises(ValidationError):
            rules.decide(leave.pk, self.fin_a, False)
        self.assertEqual(rules.balance(self.emp, self.casual, 2025)["left"], Decimal("8.0"))

    def test_engineer_cannot_decide(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4), employee=self.pm_a_profile)
        with self.assertRaises(PermissionDenied):
            rules.decide(leave.pk, self.eng_a, True)

    def test_cancel_only_own_and_not_after_start(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4))
        with self.assertRaises(PermissionDenied):
            rules.cancel(leave, self.pm_a)
        rules.decide(leave.pk, self.fin_a, True)
        leave.refresh_from_db()
        with self.assertRaises(ValidationError):  # already started (it is in the past)
            rules.cancel(leave, self.eng_a)


class LeavePageTests(LeaveTestCase):
    def test_anonymous_is_sent_to_login(self):
        self.assertEqual(self.client.get(reverse("my_leave")).status_code, 302)

    def test_request_and_approve_through_the_pages(self):
        self.login(self.eng_a)
        self.assertContains(self.client.get(reverse("my_leave")), "Casual leave")
        response = self.client.post(reverse("leave_add"), {
            "leave_type": self.casual.pk, "start_date": "2025-03-03", "end_date": "2025-03-04", "reason": "Family"})
        self.assertEqual(response.status_code, 302)
        leave = LeaveRequest.objects.get()
        self.assertEqual(leave.days, Decimal("2.0"))
        self.assertEqual(self.client.get(reverse("leave_approvals")).context["pending"], [])
        self.login(self.fin_a)
        self.assertContains(self.client.get(reverse("leave_approvals")), "Family")
        self.client.post(reverse("leave_decide", args=[leave.pk]), {"decision": "approve"})
        leave.refresh_from_db()
        self.assertEqual(leave.status, "approved")

    def test_other_company_leave_is_not_found(self):
        leave = self.ask(D(2025, 3, 3), D(2025, 3, 4))
        self.login(self.fin_b)
        self.assertEqual(self.client.post(reverse("leave_decide", args=[leave.pk]), {"decision": "approve"}).status_code, 404)


class LeavePayrollTests(PayrollTestCase):
    def setUp(self):
        super().setUp()
        rules.ensure_default_leave_types(self.company_a)
        self.unpaid = LeaveType.objects.get(company=self.company_a, name="Unpaid leave")
        self.casual = LeaveType.objects.get(company=self.company_a, name="Casual leave")

    def approved(self, start, end, leave_type):
        leave = LeaveRequest.objects.create(employee=self.emp, leave_type=leave_type, start_date=start, end_date=end)
        return rules.decide(leave.pk, self.fin_a, True)

    def test_unpaid_leave_is_deducted_once_from_a_full_salary(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.save()
        leave = self.approved(D(2025, 3, 10), D(2025, 3, 12), self.unpaid)  # 3 days; one day = 21000 / 21
        item = self.item(self.run_payroll())
        # provident fund 10% of (21,000 - 3,000) = 1,800; no tax at this level
        self.assertEqual(item.gross_pay, Decimal("21000.00"))
        self.assertEqual(self.lines(item)["Unpaid leave (3.0 days)"], Decimal("3000.00"))
        self.assertEqual(item.deductions, Decimal("4800.00"))
        self.assertEqual(item.net_pay, Decimal("16200.00"))
        leave.refresh_from_db()
        self.assertEqual(leave.deducted_in, item)
        april = self.item(self.run_payroll((D(2025, 4, 1), D(2025, 4, 30))))
        self.assertFalse(any(l.startswith("Unpaid leave") for l in self.lines(april)))

    def test_late_approved_unpaid_leave_is_deducted_in_the_next_run(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.save()
        self.run_payroll()  # March paid in full
        self.approved(D(2025, 3, 10), D(2025, 3, 10), self.unpaid)  # approved afterwards
        april = self.item(self.run_payroll((D(2025, 4, 1), D(2025, 4, 30))))
        self.assertEqual(self.lines(april)["Unpaid leave (1.0 days)"], Decimal("1000.00"))

    def test_paid_leave_does_not_reduce_a_full_salary(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.save()
        self.approved(D(2025, 3, 10), D(2025, 3, 12), self.casual)
        self.assertEqual(self.item(self.run_payroll()).gross_pay, Decimal("21000.00"))

    def test_paid_leave_counts_as_worked_time_for_pay_by_hours(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.provident_fund_rate = Decimal("0")
        self.emp.pay_by_hours = True
        self.emp.save()
        for day in (3, 4, 5, 6, 7):  # 40 hours worked
            Timesheet.objects.create(employee=self.emp, project=self.project, date=D(2025, 3, day),
                                     hours_worked=Decimal("8"), status="approved")
        self.approved(D(2025, 3, 10), D(2025, 3, 14), self.casual)  # 5 days paid leave = 40 hours
        # 80 of 168 expected hours: 21,000 x 80 / 168
        self.assertEqual(self.item(self.run_payroll()).gross_pay, Decimal("10000.00"))
