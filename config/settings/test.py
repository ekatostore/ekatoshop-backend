"""Settings for the test suite — fast and isolated."""
from .base import *  # noqa

DEBUG = False
DATABASES = {  # noqa: F405
    "default": env.db(  # noqa: F405
        "TEST_DATABASE_URL",
        default="postgres://ekato:ekato@localhost:5432/ekatoshop",
    ),
}

# Fast, insecure hasher — tests only.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Run Celery tasks inline; no broker needed.
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# Tests never talk to Resend, whatever is in .env: no key → notifications only
# log, and the Resend tests supply their own fake key and fake HTTP.
RESEND_API_KEY = ""
RESEND_WEBHOOK_SECRET = ""
SAILUP_API_KEY = ""          # tests never send real SMS either
SAILUP_WEBHOOK_SECRET = ""
# No security check unless a test turns it on (override_settings) - whatever .env says.
TURNSTILE_SECRET_KEY = ""
TURNSTILE_SITE_KEY = ""
TURNSTILE_HOSTNAMES = []

# Disable throttling in tests (rate limits aren't the unit under test here).
REST_FRAMEWORK = dict(REST_FRAMEWORK)  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {
    k: None for k in REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
}

# Axes off in tests (RBAC/negative tests perform many intentional bad logins).
AXES_ENABLED = False

# Tests may run a scheduled job twice in a row; the deploy-overlap lock isn't under test there.
SCHEDULED_TASK_LOCKS = False

# Tests send through the log-only stubs (no provider keys); the not-connected path is tested explicitly.
NOTIFICATIONS_ALLOW_STUBS = True

# Most tests use staff without 2FA; test_staff_controls switches the gate on.
STAFF_2FA_REQUIRED = False
# Existing cancel tests expect an immediate cancellation; test_refund_extras covers the window.
CANCEL_UNDO_MINUTES = 0
# Older shipment / order tests expect the previous behaviour; test_stage5b and
# test_section9b switch these on explicitly.
HANDOVER_CODE_REQUIRED = False
RISK_HOLD_FROM = 10**9

# Tests run as production does: no Django admin, no public API docs (whatever .env says).
ADMIN_ENABLED = False
API_DOCS_ENABLED = False
