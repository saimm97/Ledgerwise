"""Security helpers shared by the whole project.

* client_ip(): the real visitor address, safe to use for lockouts behind a load balancer.
* SecurityHeadersMiddleware: extra response headers (see settings for the switches).
"""
import ipaddress
import secrets

from django.conf import settings


def _valid(value):
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def client_ip(request):
    """The visitor's IP address.

    Without a proxy this is the connecting address. Behind N trusted proxies (TRUSTED_PROXY_COUNT=N) the
    address is read from the right-hand end of X-Forwarded-For, so a visitor cannot fake it by sending
    their own header. The default of 0 ignores the header entirely."""
    remote = _valid(request.META.get("REMOTE_ADDR", "")) or ""
    hops = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
    if hops <= 0:
        return remote
    parts = [p for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if len(parts) < hops:
        return remote
    return _valid(parts[-hops]) or remote


def csp_nonce(request):
    """Template context: lets inline scripts carry the per-request nonce, e.g. <script nonce="{{ csp_nonce }}">."""
    return {"csp_nonce": getattr(request, "csp_nonce", "")}


def build_csp(nonce, https_only=False, admin=False):
    """The Content-Security-Policy: scripts only from this site (or carrying this request's nonce).

    The Django admin gets a looser script rule because it is not our template code."""
    script = "'self' 'unsafe-inline'" if admin else f"'self' 'nonce-{nonce}'"
    parts = [
        "default-src 'self'",
        f"script-src {script}",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com data:",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
    if https_only:
        parts.append("upgrade-insecure-requests")
    return "; ".join(parts)


class SecurityHeadersMiddleware:
    """Adds browser protections that Django does not add by itself, including the Content-Security-Policy."""

    HEADERS = {
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)
        if getattr(settings, "CSP_ENABLED", True):
            header = ("Content-Security-Policy-Report-Only" if getattr(settings, "CSP_REPORT_ONLY", False)
                      else "Content-Security-Policy")
            admin = request.path.startswith("/" + getattr(settings, "ADMIN_URL", "admin/"))
            response.headers.setdefault(header, build_csp(request.csp_nonce, getattr(settings, "HTTPS_ONLY", False), admin))
        for name, value in self.HEADERS.items():
            response.headers.setdefault(name, value)
        # Pages with someone's money data must not be kept by shared caches or the back button.
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            response.headers.setdefault("Cache-Control", "no-store, private")
        return response
