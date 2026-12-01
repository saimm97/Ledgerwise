import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from Ledgerwise.tests import SecurityTestCase
from workforce.models import (
    Allowance, EmployeeProfile, EmployeeRecovery, PayrollRun, Timesheet, TaxSlab,
)
from workforce.services import generate_payroll, monthly_income_tax

MARCH = (datetime.date(2025, 3, 1), datetime.date(2025, 3, 31))  # 21 working days


class PayrollTestCase(SecurityTestCase):
    def setUp(self):
        super().setUp()
        # Only the employee under test is on the payroll; everyone else is out of the way.
        EmployeeProfile.objects.filter(company=self.company_a).exclude(pk=self.eng_a_profile.pk).update(is_active=False)
        self.emp = self.eng_a_profile

    def run_payroll(self, period=MARCH):
        run = PayrollRun.objects.create(company=self.company_a, period_start=period[0], period_end=period[1],
                                        created_by=self.fin_a)
        generate_payroll(run)
        return run

    def item(self, run):
        return run.items.get(employee=self.emp)

    def log(self, day, hours="8", status="approved"):
        return Timesheet.objects.create(employee=self.emp, project=self.project, date=day,
                                        hours_worked=Decimal(hours), status=status)

    def lines(self, item):
        return {l.label: l.amount for l in item.lines.all()}


class TaxTests(PayrollTestCase):
    def test_slabs_seeded_from_finance_act_2026(self):
        self.assertEqual(TaxSlab.objects.filter(is_active=True).count(), 8)

    def test_monthly_tax_hand_checked(self):
        # 50,000 a month = 600,000 a year: nothing to pay
        self.assertEqual(monthly_income_tax(Decimal("50000")), Decimal("0.00"))
        # 100,000 a month = 1.2m a year: 6,000 a year = 500 a month
        self.assertEqual(monthly_income_tax(Decimal("100000")), Decimal("500.00"))
        # 200,000 a month = 2.4m a year: 116,000 + 20% of 200,000 = 156,000 a year = 13,000 a month
        self.assertEqual(monthly_income_tax(Decimal("200000")), Decimal("13000.00"))
        # 700,000 a month = 8.4m a year: 1,424,000 + 35% of 1.4m = 1,914,000 a year = 159,500 a month
        self.assertEqual(monthly_income_tax(Decimal("700000")), Decimal("159500.00"))

    def test_edited_slab_is_used(self):
        TaxSlab.objects.filter(lower_bound=0).update(rate=Decimal("10"))
        self.assertEqual(monthly_income_tax(Decimal("1000")), Decimal("100.00"))


class PayslipTests(PayrollTestCase):
    def test_full_payslip_with_no_hours_logged(self):
        self.emp.base_salary = Decimal("200000")
        self.emp.save()
        Allowance.objects.create(employee=self.emp, name="Internet allowance", amount=Decimal("5000"))
        Allowance.objects.create(employee=self.emp, name="Petrol allowance", amount=Decimal("15000"))
        EmployeeRecovery.objects.create(employee=self.emp, kind="loan", description="Staff loan",
                                        total_amount=Decimal("25000"), monthly_installment=Decimal("10000"))
        item = self.item(self.run_payroll())
        # gross 200,000 + 5,000 + 15,000; provident fund 10% of basic 20,000;
        # taxable 220,000 - 20,000 = 200,000 a month -> tax 13,000; loan instalment 10,000
        self.assertEqual(item.gross_pay, Decimal("220000.00"))
        self.assertEqual(item.deductions, Decimal("43000.00"))
        self.assertEqual(item.net_pay, Decimal("177000.00"))
        lines = self.lines(item)
        self.assertEqual(lines["Basic pay"], Decimal("200000.00"))
        self.assertEqual(lines["Internet allowance"], Decimal("5000.00"))
        self.assertEqual(lines["Income tax"], Decimal("13000.00"))
        self.assertEqual(lines["Staff loan"], Decimal("10000.00"))
        self.assertEqual(lines["Provident fund (10.00% of basic)"], Decimal("20000.00"))

    def test_salaried_staff_get_full_salary_unless_paid_by_hours(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.provident_fund_rate = Decimal("0")
        self.emp.save()
        for day in range(3, 8):  # one week, 40 of 168 expected hours
            self.log(datetime.date(2025, 3, day))
        self.assertEqual(self.item(self.run_payroll()).gross_pay, Decimal("21000.00"))

    def test_pay_by_hours_switch_scales_salary(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.provident_fund_rate = Decimal("0")
        self.emp.pay_by_hours = True
        self.emp.save()
        for day in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14):  # 80 of 168 hours
            self.log(datetime.date(2025, 3, day))
        self.assertEqual(self.item(self.run_payroll()).gross_pay, Decimal("10000.00"))

    def test_hourly_staff_with_no_hours_still_get_a_payslip(self):
        self.emp.salary_type = "hourly"
        self.emp.base_salary = None
        self.emp.hourly_rate = Decimal("50")
        self.emp.save()
        item = self.item(self.run_payroll())
        self.assertEqual(item.gross_pay, Decimal("0.00"))
        self.assertEqual(item.net_pay, Decimal("0.00"))

    def test_loan_stops_when_paid_off_and_never_exceeds_balance(self):
        self.emp.base_salary = Decimal("20000")
        self.emp.save()
        rec = EmployeeRecovery.objects.create(employee=self.emp, total_amount=Decimal("1500"),
                                              monthly_installment=Decimal("1000"))
        self.assertEqual(rec.balance, Decimal("1500"))
        self.run_payroll()
        rec.refresh_from_db()
        self.assertEqual(rec.balance, Decimal("500.00"))
        self.run_payroll((datetime.date(2025, 4, 1), datetime.date(2025, 4, 30)))
        rec.refresh_from_db()
        self.assertEqual((rec.balance, rec.is_active), (Decimal("0.00"), False))
        third = self.item(self.run_payroll((datetime.date(2025, 5, 1), datetime.date(2025, 5, 31))))
        self.assertNotIn(rec.label, self.lines(third))

    def test_recovery_never_takes_more_than_pay_left(self):
        self.emp.base_salary = Decimal("1000")
        self.emp.save()
        EmployeeRecovery.objects.create(employee=self.emp, kind="advance", total_amount=Decimal("5000"),
                                        monthly_installment=Decimal("5000"))
        item = self.item(self.run_payroll())
        # 1,000 gross - 100 provident fund = 900 left to recover
        self.assertEqual(item.net_pay, Decimal("0.00"))
        rec = self.emp.recoveries.get()
        self.assertEqual(rec.balance, Decimal("4100.00"))

    def test_rerunning_a_run_does_not_double_deduct(self):
        run = self.run_payroll()
        with self.assertRaises(ValidationError):
            generate_payroll(run)


class LateAndFormerStaffTests(PayrollTestCase):
    def test_late_approved_timesheet_is_paid_in_next_run(self):
        self.emp.salary_type = "hourly"
        self.emp.base_salary = None
        self.emp.hourly_rate = Decimal("50")
        self.emp.provident_fund_rate = Decimal("0")
        self.emp.save()
        self.log(datetime.date(2025, 2, 10), "10")  # approved after February's run was made
        item = self.item(self.run_payroll())
        self.assertEqual(item.gross_pay, Decimal("500.00"))
        self.assertEqual(Timesheet.objects.get().payed_status, "paid")

    def test_deactivated_employee_is_paid_for_unpaid_hours_only_once(self):
        self.emp.salary_type = "hourly"
        self.emp.base_salary = None
        self.emp.hourly_rate = Decimal("50")
        self.emp.is_active = False
        self.emp.save()
        self.log(datetime.date(2025, 2, 10), "10")
        item = self.item(self.run_payroll())
        self.assertEqual(item.gross_pay, Decimal("500.00"))
        self.assertEqual(item.net_pay, Decimal("450.00"))  # 10% provident fund
        self.assertEqual(Timesheet.objects.get().payed_status, "paid")
        april = PayrollRun.objects.create(company=self.company_a, period_start=datetime.date(2025, 4, 1),
                                          period_end=datetime.date(2025, 4, 30), created_by=self.fin_a)
        with self.assertRaises(ValidationError):  # nobody left to pay
            generate_payroll(april)

    def test_deactivated_fixed_salary_staff_are_paid_by_hours_not_full_salary(self):
        self.emp.base_salary = Decimal("21000")
        self.emp.provident_fund_rate = Decimal("0")
        self.emp.is_active = False
        self.emp.save()
        for day in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14):
            self.log(datetime.date(2025, 3, day))
        self.assertEqual(self.item(self.run_payroll()).gross_pay, Decimal("10000.00"))


class PayslipPageTests(PayrollTestCase):
    def test_payslip_page_and_pdf_show_the_lines(self):
        self.emp.base_salary = Decimal("200000")
        self.emp.save()
        Allowance.objects.create(employee=self.emp, name="OPD allowance", amount=Decimal("3000"))
        item = self.item(self.run_payroll())
        self.login(self.fin_a)
        page = self.client.get(reverse("payslip", args=[item.id]))
        self.assertContains(page, "OPD allowance")
        self.assertContains(page, "Income tax")
        self.assertContains(page, "Provident fund")
        pdf = self.client.get(reverse("payslip_pdf", args=[item.id]))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
