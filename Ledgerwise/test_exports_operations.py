"""Exports and ID columns for projects, assignments, the project team and the dashboard."""
from decimal import Decimal

from django.urls import reverse

from Ledgerwise.exports import short_id
from Ledgerwise.tests import SecurityTestCase, make_person

class OperationsExportTests(SecurityTestCase):
    def get_csv(self, user, url):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode("utf-8-sig")

    def test_projects_assignments_and_team_exports(self):
        text = self.get_csv(self.fin_a, reverse("company_projects", args=[self.company_a.pk]) + "?export=csv")
        self.assertIn("Alpha project", text)
        self.assertIn(str(self.project.pk), text)
        team = self.get_csv(self.fin_a, reverse("project_detail", args=[self.project.pk]) + "?export=csv")
        self.assertIn("Role in project", team)
        hr, _ = make_person(self.company_a, "hr_b", "assign_employees")
        self.assertIn("Dev", self.get_csv(hr, reverse("project_assignments") + "?export=csv"))

    def test_other_company_project_export_is_not_found(self):
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(reverse("project_detail", args=[self.project.pk]) + "?export=csv").status_code, 404)
        self.assertEqual(self.client.get(reverse("company_projects", args=[self.company_a.pk]) + "?export=csv").status_code, 404)

    def test_dashboard_exports_only_what_the_page_shows(self):
        text = self.get_csv(self.eng_a, reverse("dashboard") + "?export=csv")
        self.assertIn("Designation", text)
        self.assertNotIn("Email", text)
        self.assertNotIn("Budget", self.get_csv(self.eng_a, reverse("dashboard") + "?export=csv&table=projects"))

    def test_pages_show_id_columns(self):
        self.client.force_login(self.fin_a)
        for url in (reverse("company_projects", args=[self.company_a.pk]), reverse("project_detail", args=[self.project.pk]),
                    reverse("dashboard"), reverse("employee_detail", args=[self.eng_a_profile.pk])):
            self.assertIn("id-cell", self.client.get(url).content.decode(), url)
