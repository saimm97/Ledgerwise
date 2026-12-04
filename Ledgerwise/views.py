"""Error pages. They use a standalone template that needs no database, session or sidebar,
so they still render when something underneath is broken."""
import logging
import uuid

from django.http import HttpResponse
from django.template import loader
from django.views.decorators.csrf import requires_csrf_token

logger = logging.getLogger(__name__)

PAGES = {
    400: ("Bad request", "We could not understand that request. Go back and try again."),
    403: ("Access denied", "You do not have permission to open this page. If you think that is wrong, ask your administrator."),
    404: ("Page not found", "The page you wanted does not exist, or it belongs to another company."),
    405: ("Action not allowed", "That page cannot be used in this way. Go back and use the buttons on the page."),
    429: ("Too many attempts", "Please wait a little while and try again."),
    500: ("Something went wrong", "An unexpected error happened on our side. It has been logged. Please try again in a moment."),
}


def _render(request, code, reference=None):
    title, message = PAGES[code]
    try:
        signed_in = bool(getattr(request, "user", None) and request.user.is_authenticated)
    except Exception:  # a broken session store must not break the error page
        signed_in = False
    context = {"code": code, "title": title, "message": message, "signed_in": signed_in,
               "home_url": "/accounts/dashboard/", "login_url": "/accounts/login/", "reference": reference}
    body = loader.render_to_string(f"errors/{code}.html", context)
    return HttpResponse(body, status=code)


@requires_csrf_token
def handler400(request, exception=None):
    return _render(request, 400)


@requires_csrf_token
def handler403(request, exception=None):
    return _render(request, 403)


@requires_csrf_token
def handler404(request, exception=None):
    return _render(request, 404)


@requires_csrf_token
def handler500(request):
    reference = uuid.uuid4().hex[:8]
    logger.error("Server error, reference %s, path %s", reference, getattr(request, "path", "?"), exc_info=True)
    return _render(request, 500, reference)


def csrf_failure(request, reason=""):
    """Shown when a form is sent with an expired or missing security token."""
    response = _render(request, 403)
    response.content = response.content.replace(
        PAGES[403][1].encode(),
        b"Your page was open for too long or the security token was missing. Go back, refresh the page and try again.")
    return response


def method_not_allowed(request):
    return _render(request, 405)
