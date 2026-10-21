"""Production settings - hardened. Requires real env values (see render.yaml and docs/DEPLOY-RENDER.md)."""
from .base import *  # noqa

DEBUG = False

# Fail loudly if the secret is left at its insecure default.
if SECRET_KEY == "dev-insecure-change-me":  # noqa: F405, S105
    raise RuntimeError("DJANGO_SECRET_KEY must be set in production.")

# drf-spectacular's checks only describe how precisely the API documentation is
# typed ("defaulting to string"); they don't affect the running app or security.
# Silenced here so `check --deploy` shows what matters.
SILENCED_SYSTEM_CHECKS = ["drf_spectacular.W001", "drf_spectacular.W002"]

# JSON only: a browser opening an API address gets plain JSON, not DRF's
# developer explorer (which also advertises the API's structure).
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]}  # noqa: F405

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")  # noqa: F405  (required)
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])  # noqa: F405
# Render tells each service its own *.onrender.com hostname.
_render_host = env("RENDER_EXTERNAL_HOSTNAME", default="")  # noqa: F405
if _render_host:
    ALLOWED_HOSTS.append(_render_host)
    CSRF_TRUSTED_ORIGINS.append(f"https://{_render_host}")

# Postgres is required in prod (no sqlite fallback). Connections are reused
# briefly and checked before use, so a request rarely opens a new one.
DATABASES = {"default": env.db("DATABASE_URL")}  # noqa: F405
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)  # noqa: F405
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

# Redis is required: rate limits, webhook duplicate checks and Celery all need it
# shared between processes. One Key Value instance can serve all three - the
# cache keys are prefixed so they never collide with Celery's.
_redis = env("CACHE_URL", default="") or env("REDIS_URL", default="")  # noqa: F405
if not _redis:
    raise RuntimeError("CACHE_URL (Redis) must be set in production.")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": _redis,
        "KEY_PREFIX": "ekato-cache",
    },
}
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=_redis)  # noqa: F405
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default=CELERY_BROKER_URL)  # noqa: F405

# Health checks answered first (no HTTPS redirect or host check - see
# apps/common/health_middleware.py); WhiteNoise serves /static/ (the admin's CSS/JS).
MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
MIDDLEWARE.insert(0, "apps.common.health_middleware.HealthCheckMiddleware")
# Frontend calls over Render's private network: HTTPS on the public host, no redirect.
MIDDLEWARE.insert(1, "apps.common.private_network.PrivateNetworkMiddleware")
MIDDLEWARE.insert(MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
                  "whitenoise.middleware.WhiteNoiseMiddleware")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --- Transport / cookie / header hardening --------------------------------
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

# Encryption keys are mandatory in production.
if not FIELD_ENCRYPTION_KEYS:  # noqa: F405
    raise RuntimeError("FIELD_ENCRYPTION_KEYS must be set in production.")

# --- Logs: everything to the console, which Render collects -------------------
# Without this, Django in production prints nothing for unhandled errors.
LOG_LEVEL = env("LOG_LEVEL", default="INFO").upper()  # noqa: F405
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "celery": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "ekatostore": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
    },
}

# --- Error tracking (optional): set SENTRY_DSN to turn it on ---------------------
SENTRY_DSN = env("SENTRY_DSN", default="").strip()  # noqa: F405
# Only a real DSN turns it on - a placeholder ("pending") must never stop the app booting.
if SENTRY_DSN.startswith(("https://", "http://")):
    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration

    from sentry_sdk.integrations.logging import ignore_logger

    # Bots probing with made-up Host headers are rejected by Django - not our bug.
    ignore_logger("django.security.DisallowedHost")
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[DjangoIntegration(), CeleryIntegration()],
        environment=env("SENTRY_ENVIRONMENT", default="production"),  # noqa: F405
        # Render sets RENDER_GIT_COMMIT: each error shows which deploy it came from.
        release=env("RENDER_GIT_COMMIT", default=None) or None,  # noqa: F405
        traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0),  # noqa: F405
        send_default_pii=False,   # customers' phone numbers and emails stay out of Sentry
    )

# Never pretend a message was sent: channels without a provider fail instead.
NOTIFICATIONS_ALLOW_STUBS = False

# Off in production regardless of DJANGO_DEBUG (base.py derives its default from it, which a
# stray DJANGO_DEBUG=true on Render would flip). Switch on only deliberately, briefly.
ADMIN_ENABLED = env.bool("DJANGO_ADMIN_ENABLED", default=False)  # noqa: F405
API_DOCS_ENABLED = env.bool("API_DOCS_ENABLED", default=False)  # noqa: F405
