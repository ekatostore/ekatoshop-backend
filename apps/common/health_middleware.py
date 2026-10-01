"""
Answers GET /health/ before any other middleware runs, so Render's health check
always reaches it: no HTTPS redirect (checks come over plain HTTP inside
Render's network) and no ALLOWED_HOSTS check (they may use an internal Host).
Everything else passes through untouched.
"""
from .views import health

HEALTH_PATHS = {"/health/", "/health"}


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD") and request.path in HEALTH_PATHS:
            return health(request)
        return self.get_response(request)
