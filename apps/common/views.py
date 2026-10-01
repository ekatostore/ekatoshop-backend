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
