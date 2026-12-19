# EcommerceBackend/health.py
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def health(request):
    """
    Platform liveness endpoint (issue #806), unauthenticated and
    unversioned: it is a probe target, not an API resource.

    Runs a lightweight database check and answers both ``/health``
    and ``/health/``:

    - ``200 {"status": "ok", "checks": {"database": "ok"}}`` when the
      process serves requests and the database responds;
    - ``503 {"status": "unavailable", "checks": {"database":
      "failing"}}`` when the database check fails.

    The ``checks`` map is where deeper checks (e.g. Celery Beat
    freshness) can be added later without changing the contract.

    Excluded from request logging (``request_log_api.constants
    .EXCLUDED_PATH_PREFIXES``): liveness probes every 30 seconds would
    otherwise be 404 noise, and a loud health check must never fill
    the observability store it is supposed to keep healthy.
    """
    checks = {}

    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except Exception:
        checks['database'] = 'failing'
        return JsonResponse(
            {'status': 'unavailable', 'checks': checks},
            status=503,
        )

    checks['database'] = 'ok'
    return JsonResponse({'status': 'ok', 'checks': checks})
