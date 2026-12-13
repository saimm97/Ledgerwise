"""Health checks for load balancers, Docker and uptime monitors. No sign-in, no company data, no secrets.

``/health/``        liveness: the process is up and answering. Never touches the database, so a slow database
                    does not make the platform restart a perfectly good web process.
``/health/ready/``  readiness: the database and the cache both answer. 503 when either does not, with only the
                    word "ok" or "fail" per part (error details go to the log, not to the public)."""
import logging
import uuid

from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


@never_cache
@require_GET
def live(request):
    return JsonResponse({"status": "ok"})


def _check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()


def _check_cache():
    key = f"health-{uuid.uuid4().hex}"
    cache.set(key, "1", 5)
    if cache.get(key) != "1":
        raise RuntimeError("cache did not return the value that was just stored")
    cache.delete(key)


@never_cache
@require_GET
def ready(request):
    checks = {}
    for name, check in (("database", _check_database), ("cache", _check_cache)):
        try:
            check()
            checks[name] = "ok"
        except Exception:
            logger.exception("Health check failed: %s", name)
            checks[name] = "fail"
    healthy = all(v == "ok" for v in checks.values())
    return JsonResponse({"status": "ok" if healthy else "unavailable", "checks": checks}, status=200 if healthy else 503)
