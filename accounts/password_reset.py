"""'Forgot password' by email.

Django's own views do the token work; these wrappers add three things:
* the answer is the same whether or not the address belongs to an account, so the form cannot be used to find out who has one;
* requests are rate limited per address and per IP;
* a broken mail server never shows the visitor an error page (it is logged instead)."""
import logging

from Ledgerwise.security import client_ip
from django.contrib.auth.views import PasswordResetConfirmView, PasswordResetView
from django.core.cache import cache
from django.shortcuts import redirect
from django.urls import reverse_lazy

logger = logging.getLogger(__name__)

RESET_PER_ADDRESS = 3      # emails to one address per window
RESET_PER_IP = 10          # requests from one IP per window
RESET_WINDOW_SECONDS = 60 * 60


def _hit(key, limit):
    """Count one request under ``key``; True when it is over ``limit``. A broken cache never blocks anyone."""
    try:
        cache.add(key, 0, RESET_WINDOW_SECONDS)
        return cache.incr(key) > limit
    except Exception:
        logger.warning("Password reset throttle cache unavailable", exc_info=True)
        return False


class ResetRequestView(PasswordResetView):
    template_name = "auth/password_reset.html"
    email_template_name = "auth/password_reset_email.txt"
    html_email_template_name = "auth/password_reset_email.html"
    subject_template_name = "auth/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    def form_valid(self, form):
        address = form.cleaned_data["email"].strip().lower()
        ip = client_ip(self.request)
        too_many = _hit(f"pwreset-ip:{ip}", RESET_PER_IP) | _hit(f"pwreset-addr:{address}", RESET_PER_ADDRESS)
        if too_many:
            return redirect(self.success_url)  # looks the same, sends nothing
        try:
            return super().form_valid(form)
        except Exception:
            logger.exception("Could not send the password reset email")
            return redirect(self.success_url)


class ResetConfirmView(PasswordResetConfirmView):
    template_name = "auth/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")
    post_reset_login = False
