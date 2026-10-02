from django.db import connection
from django.http import JsonResponse


def health(request):
    """Liveness + DB connectivity check. Public, unauthenticated."""
    db_ok = True
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
    except Exception:
        db_ok = False
    status = 200 if db_ok else 503
    return JsonResponse(
        {"status": "ok" if db_ok else "degraded", "database": db_ok},
        status=status,
    )


SCHEDULER_MAX_SILENCE = 180   # drain-outbox runs every minute; 3 missed runs = something's wrong


def health_deep(request):
    """
    GET /health/deep/ - for the uptime monitor (not Render's health check, which
    stays the fast /health/). Checks the database, the cache (Redis) and that the
    scheduler ran recently: a scheduler that died silently once left nothing
    scheduling jobs while every other check stayed green. 503 if any fails; the
    body only says which checks passed.
    """
    import time

    from django.core.cache import cache

    from apps.common.scheduling import scheduler_heartbeat

    checks = {}
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
        checks["database"] = True
    except Exception:
        checks["database"] = False
    try:
        cache.set("health:probe", "1", timeout=30)
        checks["cache"] = cache.get("health:probe") == "1"
    except Exception:
        checks["cache"] = False
    try:
        last = scheduler_heartbeat()
        checks["scheduler"] = last is not None and time.time() - last <= SCHEDULER_MAX_SILENCE
    except Exception:
        checks["scheduler"] = False
    ok = all(checks.values())
    response = JsonResponse({"status": "ok" if ok else "degraded", "checks": checks}, status=200 if ok else 503)
    response["Cache-Control"] = "no-store"
    return response
