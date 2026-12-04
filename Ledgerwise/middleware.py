from django.conf import settings

from .views import method_not_allowed


class FriendlyErrorPagesMiddleware:
    """Django answers a wrong HTTP method with a bare 405 and no body. Show the styled page instead."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 405 and not response.content.strip() and not request.path.startswith("/" + settings.ADMIN_URL):
            page = method_not_allowed(request)
            if response.has_header("Allow"):
                page["Allow"] = response["Allow"]
            return page
        return response
