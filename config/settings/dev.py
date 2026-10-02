"""Local development settings."""
from .base import *  # noqa

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0"]  # noqa: S104

# Postgres in dev (mirrors prod). Override with DATABASE_URL in .env.
DATABASES = {
    "default": env.db(  # noqa: F405
        "DATABASE_URL",
        default="postgres://ekato:ekato@localhost:5432/ekatoshop",
    ),
}

# Print emails to the console in dev.
# Email: the console unless RESEND_API_KEY is set in .env (then real sends via Resend — see base.py).

# Relaxed CORS for local frontend work.
CORS_ALLOW_ALL_ORIGINS = True

# Browsable API is handy locally.
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [  # noqa: F405
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]

# Show ekatostore app logs (incl. OTP/SMS stubs) in the console during dev.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "ekatostore": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # The worker and beat log through this too (config/celery.py): "ready", "Sending due task ...".
        "celery": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
