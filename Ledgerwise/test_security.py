from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from Ledgerwise.security import client_ip
from Ledgerwise.tests import SecurityTestCase


class ClientIpTests(TestCase):
    def request(self, remote="10.0.0.9", forwarded=None):
        extra = {"REMOTE_ADDR": remote}
        if forwarded:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return RequestFactory().get("/", **extra)

    def test_header_is_ignored_without_trusted_proxies(self):
        self.assertEqual(client_ip(self.request(forwarded="1.2.3.4")), "10.0.0.9")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_uses_address_added_by_the_trusted_proxy_not_the_one_the_visitor_wrote(self):
        # the visitor sent "6.6.6.6"; our proxy appended the address it actually saw
        self.assertEqual(client_ip(self.request(forwarded="6.6.6.6, 203.0.113.7")), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_two_proxies(self):
        self.assertEqual(client_ip(self.request(forwarded="6.6.6.6, 203.0.113.7, 10.1.1.1")), "203.0.113.7")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_missing_or_garbage_header_falls_back_to_connecting_address(self):
        self.assertEqual(client_ip(self.request()), "10.0.0.9")
        self.assertEqual(client_ip(self.request(forwarded="not-an-ip")), "10.0.0.9")

    @override_settings(TRUSTED_PROXY_COUNT=3)
    def test_fewer_hops_than_expected_falls_back(self):
        self.assertEqual(client_ip(self.request(forwarded="1.1.1.1")), "10.0.0.9")


class HeaderAndSessionTests(SecurityTestCase):
    def test_extra_headers_present(self):
        response = self.client.get(reverse("login"))
        self.assertIn("camera=()", response["Permissions-Policy"])
        self.assertEqual(response["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertEqual(response["X-Frame-Options"], "DENY")

    def test_signed_in_pages_are_not_cached(self):
        self.client.force_login(self.fin_a)
        self.assertIn("no-store", self.client.get(reverse("dashboard"))["Cache-Control"])

    def test_session_expires_after_idle_time_and_renews_on_use(self):
        from django.conf import settings
        self.client.force_login(self.fin_a)
        self.client.get(reverse("dashboard"))
        self.assertEqual(self.client.session.get_expiry_age(), settings.SESSION_IDLE_MINUTES * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)

    def test_login_lockout_counts_the_real_address_not_the_proxy(self):
        from django.core.cache import cache
        cache.clear()
        with override_settings(TRUSTED_PROXY_COUNT=1):
            for _ in range(30):
                self.client.post(reverse("login"), {"username": "nobody", "password": "wrong"},
                                 REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="198.51.100.5")
            blocked = self.client.post(reverse("login"), {"username": "nobody", "password": "wrong"},
                                       REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="198.51.100.5")
            other = self.client.post(reverse("login"), {"username": "nobody", "password": "wrong"},
                                     REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="198.51.100.99")
        self.assertEqual(blocked.status_code, 429)
        self.assertNotEqual(other.status_code, 429)

    def test_admin_url_is_configurable(self):
        from django.conf import settings
        self.assertTrue(settings.ADMIN_URL.endswith("/"))
        self.assertEqual(self.client.get("/" + settings.ADMIN_URL).status_code, 302)


class ContentSecurityPolicyTests(SecurityTestCase):
    def policy(self, url="/accounts/login/"):
        return self.client.get(url)["Content-Security-Policy"]

    def test_policy_allows_only_own_scripts_and_blocks_framing_and_plugins(self):
        policy = self.policy()
        self.assertIn("script-src 'self' 'nonce-", policy)
        self.assertNotIn("'unsafe-inline'", policy.split("script-src")[1].split(";")[0])
        for rule in ("object-src 'none'", "frame-ancestors 'none'", "base-uri 'self'", "form-action 'self'"):
            self.assertIn(rule, policy)
        self.assertNotIn("cdn.jsdelivr", policy)

    def test_nonce_is_new_for_every_request(self):
        self.assertNotEqual(self.policy(), self.policy())

    def test_inline_scripts_carry_the_nonce_from_the_header(self):
        from django.template import Context, Template
        request = RequestFactory().get("/")
        request.csp_nonce = "abc123"
        from Ledgerwise.security import csp_nonce
        html = Template('<script nonce="{{ csp_nonce }}"></script>').render(Context(csp_nonce(request)))
        self.assertEqual(html, '<script nonce="abc123"></script>')

    @override_settings(CSP_REPORT_ONLY=True)
    def test_report_only_switch(self):
        response = self.client.get("/accounts/login/")
        self.assertIn("Content-Security-Policy-Report-Only", response)
        self.assertNotIn("Content-Security-Policy", [h for h in response.headers if h == "Content-Security-Policy"])

    @override_settings(CSP_ENABLED=False)
    def test_can_be_switched_off(self):
        self.assertNotIn("Content-Security-Policy", self.client.get("/accounts/login/"))

    def test_admin_keeps_working_with_its_own_scripts(self):
        from django.conf import settings
        policy = self.client.get("/" + settings.ADMIN_URL + "login/")["Content-Security-Policy"]
        self.assertIn("script-src 'self' 'unsafe-inline'", policy)

    def test_no_template_uses_inline_handlers_javascript_urls_or_unnonced_scripts(self):
        """The policy would silently break these, so no page may rely on them."""
        import pathlib
        import re
        root = pathlib.Path(__file__).resolve().parent.parent
        problems = []
        for path in root.rglob("*.html"):
            if "templates" not in path.relative_to(root).parts[:-1] or any(
                    part in {".venv", "venv", "node_modules", "staticfiles"} or part.startswith("_parked")
                    for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(root)
            if re.search(r"\son[a-z]+\s*=\s*[\"']", text):
                problems.append(f"{rel}: inline event handler")
            if re.search(r"href\s*=\s*[\"']\s*javascript:", text, re.I):
                problems.append(f"{rel}: javascript: link")
            for tag in re.findall(r"<script\b[^>]*>", text):
                if "src=" in tag or "application/json" in tag or "nonce=" in tag:
                    if "src=" in tag and re.search(r"src=[\"']https?://", tag):
                        problems.append(f"{rel}: script loaded from another site")
                    continue
                problems.append(f"{rel}: inline script without nonce")
        self.assertEqual(problems, [])
