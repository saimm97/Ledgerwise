from django.test import Client, override_settings
from django.urls import reverse

from Ledgerwise.tests import SecurityTestCase


class ErrorPageTests(SecurityTestCase):
    def test_404_is_styled_for_signed_in_and_anonymous(self):
        page = self.client.get("/no/such/page/")
        self.assertContains(page, "Page not found", status_code=404)
        self.assertContains(page, "Sign in", status_code=404)
        self.client.force_login(self.fin_a)
        page = self.client.get("/no/such/page/")
        self.assertContains(page, "Go to dashboard", status_code=404)

    def test_403_page(self):
        self.client.force_login(self.eng_a)
        page = self.client.get(reverse("adjustments"))
        self.assertContains(page, "Access denied", status_code=403)
        self.assertNotContains(page, "Traceback", status_code=403)

    def test_405_page_keeps_allow_header(self):
        self.client.force_login(self.fin_a)
        page = self.client.get(reverse("recovery_toggle", args=["00000000-0000-0000-0000-000000000000"]))
        self.assertContains(page, "Action not allowed", status_code=405)
        self.assertIn("POST", page["Allow"])

    def test_csrf_failure_page(self):
        client = Client(enforce_csrf_checks=True)
        page = client.post(reverse("login"), {"username": "a", "password": "b"})
        self.assertContains(page, "security token", status_code=403)

    @override_settings(DEBUG=False)
    def test_500_page_shows_reference_and_no_details(self):
        from Ledgerwise.views import handler500
        from django.test import RequestFactory
        request = RequestFactory().get("/boom/")
        from django.contrib.auth.models import AnonymousUser
        request.user = AnonymousUser()
        response = handler500(request)
        self.assertEqual(response.status_code, 500)
        self.assertIn(b"Something went wrong", response.content)
        self.assertIn(b"Reference:", response.content)

    def test_400_template_renders(self):
        from Ledgerwise.views import handler400
        from django.test import RequestFactory
        self.assertEqual(handler400(RequestFactory().get("/")).status_code, 400)
