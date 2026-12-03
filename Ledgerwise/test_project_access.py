import io
import shutil
import tempfile
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from PIL import Image

from Ledgerwise.tests import PASSWORD, SecurityTestCase, make_person
from operations.models import Client, EmployeeProject, Project

TMP_MEDIA = tempfile.mkdtemp()


def png_bytes(size=(600, 300)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (20, 120, 90)).save(buffer, "PNG")
    return buffer.getvalue()


class AccessBase(SecurityTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        client = Client.objects.create(company=cls.company_a, name="C2", email="c2@example.com", phone="1")
        cls.other = Project.objects.create(company=cls.company_a, client=client, name="Unrelated project",
                                           budget=Decimal("100"), status="active")
        cls.hr, cls.hr_profile = make_person(cls.company_a, "hr_a", "view_all_projects", "assign_employees")
        cls.eng2, cls.eng2_profile = make_person(cls.company_a, "eng2_a", "add_timesheet")

    def names(self, response):
        return {p.name for p in response.context["projects"]}


class ProjectVisibilityTests(AccessBase):

    def test_engineer_sees_only_assigned_projects(self):
        self.client.force_login(self.eng_a)
        page = self.client.get(reverse("company_projects", args=[self.company_a.pk]))
        self.assertEqual(self.names(page), {"Alpha project"})
        self.assertEqual(self.client.get(reverse("project_detail", args=[self.project.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("project_detail", args=[self.other.pk])).status_code, 404)

    def test_engineer_with_no_assignments_sees_nothing(self):
        self.client.force_login(self.eng2)
        page = self.client.get(reverse("company_projects", args=[self.company_a.pk]))
        self.assertEqual(self.names(page), set())
        self.assertEqual(self.client.get(reverse("project_detail", args=[self.project.pk])).status_code, 404)

    def test_dashboard_lists_only_own_projects(self):
        self.client.force_login(self.eng_a)
        page = self.client.get(reverse("dashboard"))
        self.assertEqual({p.name for p in page.context["active_projects"]}, set())  # Alpha project is not 'active'
        self.project.status = "active"
        self.project.save()
        page = self.client.get(reverse("dashboard"))
        self.assertEqual({p.name for p in page.context["active_projects"]}, {"Alpha project"})

    def test_finance_and_hr_see_every_project(self):
        for user in (self.fin_a, self.hr):
            self.client.force_login(user)
            page = self.client.get(reverse("company_projects", args=[self.company_a.pk]))
            self.assertEqual(self.names(page), {"Alpha project", "Unrelated project"})

    def test_rows_link_to_the_project(self):
        self.client.force_login(self.fin_a)
        page = self.client.get(reverse("company_projects", args=[self.company_a.pk]))
        self.assertContains(page, f'data-href="{reverse("project_detail", args=[self.project.pk])}"')

    def test_timeline_of_an_unassigned_project_is_hidden(self):
        self.client.force_login(self.eng2)
        self.assertEqual(self.client.get(reverse("project_timeline", args=[self.project.pk])).status_code, 404)


class HRAssignmentTests(AccessBase):
    def test_hr_can_assign_and_remove(self):
        self.client.force_login(self.hr)
        self.assertEqual(self.client.get(reverse("project_assignments")).status_code, 200)
        self.client.post(reverse("project_assignments"), {
            "employee": self.eng2_profile.pk, "project": self.other.pk, "role_in_project": "QA"})
        link = EmployeeProject.objects.get(employee=self.eng2_profile, project=self.other)
        self.client.force_login(self.eng2)
        self.assertEqual(self.client.get(reverse("project_detail", args=[self.other.pk])).status_code, 200)
        self.client.force_login(self.hr)
        self.client.post(reverse("project_assignments"), {"remove": link.pk})
        self.assertFalse(EmployeeProject.objects.filter(pk=link.pk).exists())

    def test_hr_can_assign_from_the_project_page(self):
        self.client.force_login(self.hr)
        self.client.post(reverse("project_detail", args=[self.other.pk]),
                         {"employee": self.eng2_profile.pk, "role_in_project": "Dev"})
        self.assertTrue(EmployeeProject.objects.filter(employee=self.eng2_profile, project=self.other).exists())

    def test_engineers_cannot_use_the_screen(self):
        self.client.force_login(self.eng_a)
        self.assertEqual(self.client.get(reverse("project_assignments")).status_code, 403)
        response = self.client.post(reverse("project_assignments"), {
            "employee": self.eng_a_profile.pk, "project": self.other.pk, "role_in_project": "x"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(EmployeeProject.objects.filter(project=self.other).exists())

    def test_other_companies_people_and_links_are_refused(self):
        self.client.force_login(self.hr)
        response = self.client.post(reverse("project_assignments"), {
            "employee": self.fin_b_profile.pk, "project": self.other.pk, "role_in_project": "x"})
        self.assertEqual(response.status_code, 200)  # form error, nothing saved
        self.assertFalse(EmployeeProject.objects.filter(employee=self.fin_b_profile).exists())
        foreign = EmployeeProject.objects.create(project=Project.objects.create(
            company=self.company_b, client=Client.objects.create(company=self.company_b, name="B", email="b@x.com", phone="1"),
            name="Beta project", budget=Decimal("1")), employee=self.fin_b_profile, role_in_project="x")
        self.assertEqual(self.client.post(reverse("project_assignments"), {"remove": foreign.pk}).status_code, 404)
        self.assertTrue(EmployeeProject.objects.filter(pk=foreign.pk).exists())


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class SettingsTests(SecurityTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def upload(self, data, name="me.png"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(reverse("settings"), {"upload_picture": "1", "picture": SimpleUploadedFile(name, data)})

    def test_picture_is_resized_and_served_to_company_members_only(self):
        self.client.force_login(self.eng_a)
        self.assertRedirects(self.upload(png_bytes()), reverse("settings"))
        self.eng_a.refresh_from_db()
        with Image.open(self.eng_a.avatar.path) as image:
            self.assertEqual(image.size, (256, 256))
        self.assertEqual(self.client.get(self.eng_a.avatar_url).status_code, 200)
        self.client.force_login(self.pm_a)
        self.assertEqual(self.client.get(self.eng_a.avatar_url).status_code, 200)
        self.client.force_login(self.fin_b)
        self.assertEqual(self.client.get(self.eng_a.avatar_url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.eng_a.avatar_url).status_code, 302)

    def test_a_file_that_is_not_a_picture_is_refused(self):
        self.client.force_login(self.eng_a)
        response = self.upload(b"<script>alert(1)</script>", name="evil.png")
        self.assertEqual(response.status_code, 200)
        self.eng_a.refresh_from_db()
        self.assertFalse(self.eng_a.avatar)

    def test_picture_can_be_replaced_and_removed(self):
        self.client.force_login(self.eng_a)
        self.upload(png_bytes())
        self.eng_a.refresh_from_db()
        first = self.eng_a.avatar.path
        self.upload(png_bytes((300, 300)))
        self.eng_a.refresh_from_db()
        import os
        self.assertFalse(os.path.exists(first))
        self.client.post(reverse("settings"), {"remove_picture": "1"})
        self.eng_a.refresh_from_db()
        self.assertFalse(self.eng_a.avatar)

    def test_password_change_needs_the_old_password_and_keeps_you_signed_in(self):
        self.client.force_login(self.eng_a)
        bad = self.client.post(reverse("settings"), {"change_password": "1", "old_password": "wrong",
                                                     "new_password1": "Brand-new-pass-77", "new_password2": "Brand-new-pass-77"})
        self.assertEqual(bad.status_code, 200)
        self.eng_a.refresh_from_db()
        self.assertTrue(self.eng_a.check_password(PASSWORD))
        good = self.client.post(reverse("settings"), {"change_password": "1", "old_password": PASSWORD,
                                                      "new_password1": "Brand-new-pass-77", "new_password2": "Brand-new-pass-77"})
        self.assertRedirects(good, reverse("settings"))
        self.eng_a.refresh_from_db()
        self.assertTrue(self.eng_a.check_password("Brand-new-pass-77"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_settings_needs_login(self):
        self.assertEqual(self.client.get(reverse("settings")).status_code, 302)
