from decimal import Decimal

from django.urls import reverse

from Ledgerwise.test_payroll import PayrollTestCase
from workforce.models import Allowance, EmployeeRecovery


def money(value):
    return Decimal(value)


class AdjustmentScreenTests(PayrollTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.fin_a)

    def add_recovery(self, **extra):
        data = {"employee": self.emp.pk, "kind": "loan", "description": "Bike loan",
                "total_amount": "900", "monthly_installment": "300"}
        data.update(extra)
        return self.client.post(reverse("recovery_add"), data)

    def test_only_finance_can_open_the_screens(self):
        self.assertEqual(self.client.get(reverse("adjustments")).status_code, 200)
        for user in (self.eng_a, self.pm_a):
            self.client.force_login(user)
            for name in ("adjustments", "allowance_add", "recovery_add"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("adjustments")).status_code, 302)

    def test_allowance_can_be_added_and_flows_into_payroll(self):
        response = self.client.post(reverse("allowance_add"), {
            "employee": self.emp.pk, "name": "Internet", "amount": "100", "taxable": "on", "is_active": "on"})
        self.assertRedirects(response, reverse("adjustments"))
        allowance = Allowance.objects.get(employee=self.emp, name="Internet")
        self.assertEqual(allowance.amount, money("100"))
        item = self.item(self.run_payroll())
        self.assertEqual(self.lines(item)["Internet"], money("100"))

    def test_allowance_must_be_positive(self):
        response = self.client.post(reverse("allowance_add"), {"employee": self.emp.pk, "name": "X", "amount": "0"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Allowance.objects.filter(name="X").exists())

    def test_other_companies_staff_cannot_be_used(self):
        response = self.client.post(reverse("allowance_add"), {
            "employee": self.fin_b_profile.pk, "name": "Sneaky", "amount": "50"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Allowance.objects.filter(name="Sneaky").exists())
        foreign = Allowance.objects.create(employee=self.fin_b_profile, name="Theirs", amount=money("5"))
        self.assertEqual(self.client.get(reverse("allowance_edit", args=[foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("allowance_toggle", args=[foreign.pk])).status_code, 404)
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)

    def test_list_only_shows_own_company(self):
        Allowance.objects.create(employee=self.fin_b_profile, name="Theirs only", amount=money("5"))
        Allowance.objects.create(employee=self.emp, name="Ours only", amount=money("5"))
        page = self.client.get(reverse("adjustments"))
        self.assertContains(page, "Ours only")
        self.assertNotContains(page, "Theirs only")

    def test_recovery_starts_at_the_full_total_and_is_taken_in_instalments(self):
        self.assertRedirects(self.add_recovery(), reverse("adjustments"))
        rec = EmployeeRecovery.objects.get(employee=self.emp)
        self.assertEqual(rec.balance, money("900"))
        item = self.item(self.run_payroll())
        self.assertEqual(self.lines(item)["Bike loan"], money("300"))
        rec.refresh_from_db()
        self.assertEqual(rec.balance, money("600"))

    def test_instalment_cannot_exceed_the_total(self):
        response = self.add_recovery(monthly_installment="1000")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EmployeeRecovery.objects.exists())

    def test_penalty_needs_a_reason(self):
        response = self.add_recovery(kind="penalty", description="")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EmployeeRecovery.objects.exists())

    def test_total_and_type_are_locked_after_saving_but_instalment_can_change(self):
        self.add_recovery()
        rec = EmployeeRecovery.objects.get()
        self.client.post(reverse("recovery_edit", args=[rec.pk]), {
            "kind": "penalty", "total_amount": "5", "monthly_installment": "100",
            "description": "Bike loan", "is_active": "on"})
        rec.refresh_from_db()
        self.assertEqual((rec.kind, rec.total_amount, rec.monthly_installment), ("loan", money("900"), money("100")))
        self.assertEqual(rec.balance, money("900"))

    def test_stopping_a_recovery_stops_the_deductions_and_resuming_restarts_them(self):
        self.add_recovery()
        rec = EmployeeRecovery.objects.get()
        self.client.post(reverse("recovery_toggle", args=[rec.pk]))
        rec.refresh_from_db()
        self.assertFalse(rec.is_active)
        item = self.item(self.run_payroll())
        self.assertNotIn("Bike loan", self.lines(item))
        self.client.post(reverse("recovery_toggle", args=[rec.pk]))
        rec.refresh_from_db()
        self.assertTrue(rec.is_active)

    def test_a_paid_off_recovery_cannot_be_switched_back_on(self):
        rec = EmployeeRecovery.objects.create(employee=self.emp, total_amount=money("100"),
                                              monthly_installment=money("100"), balance=money("0"), is_active=False)
        self.client.post(reverse("recovery_toggle", args=[rec.pk]))
        rec.refresh_from_db()
        self.assertFalse(rec.is_active)
        response = self.client.post(reverse("recovery_edit", args=[rec.pk]), {
            "description": "", "monthly_installment": "100", "is_active": "on"})
        self.assertEqual(response.status_code, 200)

    def test_toggle_needs_post(self):
        allowance = Allowance.objects.create(employee=self.emp, name="A", amount=money("5"))
        self.assertEqual(self.client.get(reverse("allowance_toggle", args=[allowance.pk])).status_code, 405)

    def test_switched_off_allowance_is_not_paid(self):
        allowance = Allowance.objects.create(employee=self.emp, name="Petrol", amount=money("70"))
        self.client.post(reverse("allowance_toggle", args=[allowance.pk]))
        item = self.item(self.run_payroll())
        self.assertNotIn("Petrol", self.lines(item))

    def test_filtering_by_employee_and_a_bad_id_does_not_crash(self):
        Allowance.objects.create(employee=self.emp, name="Mine", amount=money("5"))
        Allowance.objects.create(employee=self.pm_a_profile, name="Hers", amount=money("5"))
        page = self.client.get(reverse("adjustments"), {"employee": self.emp.pk})
        self.assertContains(page, "Mine")
        self.assertNotContains(page, "Hers")
        self.assertEqual(self.client.get(reverse("adjustments"), {"employee": "not-a-uuid"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("adjustments"), {"employee": self.fin_b_profile.pk}).status_code, 200)
