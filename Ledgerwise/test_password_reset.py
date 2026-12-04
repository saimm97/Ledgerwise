import re
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from Ledgerwise.tests import PASSWORD, SecurityTestCase

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@override_settings(CACHES=LOCMEM, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PasswordResetTests(SecurityTestCase):
    def ask(self, email):
        return self.client.post(reverse("password_reset"), {"email": email})

    def link_from(self, message):
        return re.search(r"https?://\S+/password-reset/\S+", message.body).group(0)

    def test_login_page_links_to_the_form(self):
        self.assertContains(self.client.get(reverse("login")), reverse("password_reset"))

    def test_known_address_gets_one_email_with_the_username(self):
        response = self.ask(self.eng_a.email)
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.eng_a.email])
        self.assertIn(self.eng_a.username, mail.outbox[0].body)
        self.assertTrue(mail.outbox[0].alternatives)  # the HTML version

    def test_unknown_and_inactive_addresses_look_identical_but_send_nothing(self):
        self.eng_a.is_active = False
        self.eng_a.save()
        first = self.ask("nobody@example.com")
        second = self.ask(self.eng_a.email)
        self.assertEqual(first.url, second.url)
        self.assertEqual(len(mail.outbox), 0)

    def test_the_email_is_case_insensitive(self):
        self.ask(self.eng_a.email.upper())
        self.assertEqual(len(mail.outbox), 1)

    def test_link_sets_a_new_password_and_works_once(self):
        self.ask(self.eng_a.email)
        link = self.link_from(mail.outbox[0])
        page = self.client.get(link, follow=True)
        self.assertEqual(page.status_code, 200)
        done = self.client.post(page.request["PATH_INFO"], {"new_password1": "Fresh-pass-8841", "new_password2": "Fresh-pass-8841"})
        self.assertRedirects(done, reverse("password_reset_complete"))
        self.eng_a.refresh_from_db()
        self.assertTrue(self.eng_a.check_password("Fresh-pass-8841"))
        self.assertFalse(self.eng_a.check_password(PASSWORD))
        self.assertContains(self.client.get(link, follow=True), "expired")  # used up

    def test_weak_password_is_refused(self):
        self.ask(self.eng_a.email)
        page = self.client.get(self.link_from(mail.outbox[0]), follow=True)
        response = self.client.post(page.request["PATH_INFO"], {"new_password1": "12345678", "new_password2": "12345678"})
        self.assertEqual(response.status_code, 200)
        self.eng_a.refresh_from_db()
        self.assertTrue(self.eng_a.check_password(PASSWORD))

    def test_tampered_link_is_refused(self):
        response = self.client.get(reverse("password_reset_confirm", args=["MQ", "bad-token"]), follow=True)
        self.assertContains(response, "expired")

    def test_old_sessions_end_when_the_password_is_reset(self):
        self.client.force_login(self.eng_a)
        other = self.client_class()
        self.ask(self.eng_a.email)
        page = other.get(self.link_from(mail.outbox[0]), follow=True)
        other.post(page.request["PATH_INFO"], {"new_password1": "Fresh-pass-8841", "new_password2": "Fresh-pass-8841"})
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_requests_are_rate_limited_per_address(self):
        for _ in range(6):
            self.assertRedirects(self.ask(self.eng_a.email), reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 3)

    def test_a_broken_mail_server_does_not_show_an_error(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("smtp down")):
            self.assertRedirects(self.ask(self.eng_a.email), reverse("password_reset_done"))

    def test_invalid_address_shows_the_form_again(self):
        self.assertEqual(self.ask("not-an-email").status_code, 200)
