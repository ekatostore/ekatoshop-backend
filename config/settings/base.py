"""
Base settings shared by all environments.
ekatostore backend — Phase 0 (foundations).
Env-driven (12-factor); secrets never live in code.
"""
from pathlib import Path

import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, []),
    CORS_ALLOWED_ORIGINS=(list, []),
)
# Load a local .env if present (never committed).
environ.Env.read_env(BASE_DIR / ".env")

# --- Core -----------------------------------------------------------------
# Overridden by a real secret in prod; insecure placeholder only for local/dev.
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# Django admin and the API docs are OFF in production unless switched on. The admin signs
# staff in with a password alone - no 2FA, approvals, idle sign-out or Ops audit trail -
# and the docs publish a map of every endpoint. Turn on only briefly, behind a hard-to-guess
# path (DJANGO_ADMIN_URL), when you genuinely need them.
ADMIN_ENABLED = env.bool("DJANGO_ADMIN_ENABLED", default=DEBUG)
ADMIN_URL = env("DJANGO_ADMIN_URL", default="admin/")
API_DOCS_ENABLED = env.bool("API_DOCS_ENABLED", default=DEBUG)

# --- Applications ---------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "django_celery_beat",   # beat keeps its run history in Postgres (survives deploys)
    "corsheaders",
    "drf_spectacular",
    "django_filters",
    "axes",
    "csp",
]
LOCAL_APPS = [
    "apps.common",
    "apps.accounts",
    "apps.catalog",
    "apps.campaigns",
    "apps.ledger",
    "apps.orders",
    "apps.fulfillment",
    "apps.finance",
    "apps.engagement",
    "apps.notifications",
    "apps.platform",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "csp.middleware.CSPMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.http.ConditionalGetMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Identity -------------------------------------------------------------
# Staff are the Django-auth users (admin + permissions). Customers are a
# separate model with their own phone/OTP auth (added in Phase 1).
AUTH_USER_MODEL = "accounts.StaffUser"
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# --- Database -------------------------------------------------------------
# Postgres in real environments; sqlite fallback keeps local/dev/CI simple.
DATABASES = {
    "default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
}

# --- Passwords ------------------------------------------------------------
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- I18N / TZ ------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Accra"
USE_I18N = True
USE_TZ = True

# --- Static ---------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- DRF ------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    # Deny-by-default: every endpoint requires an explicit opt-out.
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.common.throttles.AnonRateThrottle",
        "apps.common.throttles.UserRateThrottle",
        "apps.common.throttles.ScopedRateThrottle",
    ],
    # Friendly rate-limit messages ("try again in 57 minutes"); everything else is DRF's default.
    "EXCEPTION_HANDLER": "apps.common.exceptions.exception_handler",
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min",
        "user": "1000/hour",
        "login": "10/min",
        "otp": "6/min",
        "signup": "20/hour",
        "reset": "6/15m",          # longest wait 15 min (codes still have per-number caps + Turnstile)
        "webhook": "2000/min",
        "search": "120/min",   # ⌘K global search (typing); own bucket
        "events": "600/min",   # storefront funnel tracking
        "uploads": "20/hour",  # buyer photo upload signing
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "ekatostore API",
    "DESCRIPTION": "Group-buying / pre-order commerce backend.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Emit separate `<Name>Request` components that omit read-only fields, so
    # generated clients don't require id/status/created_at/etc. in POST/PUT
    # bodies (read+write share one serializer per viewset).
    "COMPONENT_SPLIT_REQUEST": True,
    # Stable names for choice sets that share a generic field name (status,
    # channel, kind, stage, ...). Without these, drf-spectacular auto-names
    # collisions with a volatile hash suffix (StatusE83Enum) that can churn
    # between regenerations and destabilise the frontend's generated types.
    "ENUM_NAME_OVERRIDES": {
        # status
        "CampaignStatusEnum": "apps.campaigns.enums.CampaignStatus",
        "OrderStatusEnum": "apps.orders.enums.OrderStatus",
        "PaymentStatusEnum": "apps.orders.enums.PaymentStatus",
        "RefundStatusEnum": "apps.finance.enums.RefundStatus",
        "TransferStatusEnum": "apps.finance.enums.TransferStatus",
        "NotificationStatusEnum": "apps.notifications.enums.NotificationStatus",
        "JobStatusEnum": "apps.platform.enums.JobStatus",
        "ReferralStatusEnum": "apps.engagement.enums.ReferralStatus",
        "ProductRequestStatusEnum": "apps.engagement.enums.ProductRequestStatus",
        "SupportStatusEnum": "apps.engagement.enums.SupportStatus",
        "InvitationStatusEnum": "apps.accounts.enums.InvitationStatus",
        # shop status filter (subset of CampaignStatus)
        "ShopVisibleStatusEnum": ["live", "closing", "target_met"],
        # stages
        "POStageEnum": "apps.fulfillment.enums.POStage",
        "ShipStageEnum": "apps.fulfillment.enums.ShipStage",
        # channels
        "PaymentChannelEnum": "apps.orders.enums.PaymentChannel",
        # notifications.Channel and accounts.ContactChannel share the same
        # value set (email/push/sms/whatsapp) — one enum name covers both.
        "CommsChannelEnum": "apps.notifications.enums.Channel",
        # kinds
        "SupplierPaymentKindEnum": "apps.fulfillment.enums.SupplierPaymentKind",
        "ProductMediaKindEnum": ["image", "doc"],
        # Sets added since. Overrides are matched by VALUES (labels ignored), so a value
        # list may appear only once: CommsChannelEnum and LanguageEnum also cover the
        # plain ["sms", "push", "whatsapp", "email"] and ["en", "tw"] lists. Lists of the
        # same codes are kept in the same order so one name covers them, however compared.
        # method
        "CheckoutMethodEnum": ["card", "momo", "saved_card", "transfer"],
        "StaffPaymentMethodEnum": ["momo", "cash", "payment_link"],
        "SupplierPayMethodEnum": ["bank_wire", "alipay", "wechat", "cash", "other"],
        "TwoFactorMethodEnum": ["authenticator", "sms"],
        # provider
        "MomoNetworkEnum": ["mtn", "vod", "atl"],
        "MomoProviderNameEnum": ["MTN MoMo", "Telecel Cash", "AirtelTigo Money"],
        "PayoutProviderEnum": ["paystack", "mtn_momo", "telecel_cash", "at_money"],
        # channel
        "PaystackChannelEnum": ["mobile_money", "bank", "card_hosted"],
        "MessageChannelEnum": ["sms", "whatsapp", "email"],   # template test sends, campaign nudge tests
        "CodeChannelEnum": ["sms", "email"],
        # mode
        "ShipModeEnum": "apps.fulfillment.enums.ShipMode",
        "ChannelSendModeEnum": [("all", "All messages"), ("receipts_only", "Receipts only")],
        # language
        "LanguageEnum": "apps.accounts.enums.Language",
        # resolution
        "RefundResolutionEnum": "apps.finance.enums.RefundResolution",
        "ReconResolutionEnum": ["timing", "fee", "manual_payment", "duplicate", "write_off", "investigating", "other"],
        # state
        "TemplateStateEnum": "apps.notifications.enums.TemplateState",
        "StepStateEnum": ["done", "current", "upcoming"],
        "TierStateEnum": ["closed", "current", "upcoming"],
        # tone (staff alerts and audit summaries)
        "ToneEnum": [("good", "good"), ("warn", "warn"), ("bad", "bad"), ("info", "info"), ("neutral", "neutral")],
    },
}

# --- Caching --------------------------------------------------------------
# Local-memory by default; prod swaps in Redis.
# In-process cache by default (fine for one dev server; restarting it clears rate
# limits). Set CACHE_URL (Redis, e.g. redis://localhost:6379/2) in production so
# every worker shares rate-limit counters and webhook duplicate checks.
CACHE_URL = env("CACHE_URL", default="")
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": CACHE_URL}
        if CACHE_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    ),
}

# --- Celery ---------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/1")
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True

# --- CORS -----------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True

# --- Identity / sessions (Phase 1b) --------------------------------------
STAFF_SESSION_IDLE_HOURS = 8   # legacy; STAFF_SESSION_IDLE_MINUTES wins
# Staff are signed out after this long with no activity (each request extends it).
STAFF_SESSION_IDLE_MINUTES = env.int("STAFF_SESSION_IDLE_MINUTES", default=30)
# Every staff member must set up two-step verification before using Ops.
STAFF_2FA_REQUIRED = env.bool("STAFF_2FA_REQUIRED", default=True)
# Proof of delivery: orders are delivered only when staff enter the buyer's handover code.
HANDOVER_CODE_REQUIRED = env.bool("HANDOVER_CODE_REQUIRED", default=True)
# A buyer's cancellation waits this long (they can undo it) before it happens. 0 = at once.
CANCEL_UNDO_MINUTES = env.int("CANCEL_UNDO_MINUTES", default=5)
# Orders at or above this from a new account to a new address are held for a quick check.
RISK_HOLD_FROM = env.int("RISK_HOLD_FROM", default=5000)
CUSTOMER_SESSION_DAYS = 30
PASSWORD_RESET_MINUTES = 30
TWOFA_PENDING_MINUTES = 10
TWOFA_BACKUP_CODE_COUNT = 10
# ---- Email (Resend) ----
# With RESEND_API_KEY set, all email (Django send_mail/EmailMessage and the
# notifications engine) goes through Resend; without it, emails print to the
# console. DEFAULT_FROM_EMAIL must be on a domain verified in Resend.
RESEND_API_KEY = env("RESEND_API_KEY", default="")
RESEND_WEBHOOK_SECRET = env("RESEND_WEBHOOK_SECRET", default="")
RESEND_API_BASE = env("RESEND_API_BASE", default="https://api.resend.com")
EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default="apps.common.email_backends.ResendEmailBackend" if RESEND_API_KEY else "django.core.mail.backends.console.EmailBackend",
)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Ekatostore <no-reply@ekatostore.co>")

# ---- Notification channels ----
# A channel without a provider (WhatsApp, push - or email/SMS with no API key)
# fails its messages ("not connected") and can't be switched on. Development
# can instead log them, to work without real keys. Never on in production.
NOTIFICATIONS_ALLOW_STUBS = env.bool("NOTIFICATIONS_ALLOW_STUBS", default=DEBUG)

# ---- SMS (Sailup) ----
# With SAILUP_API_KEY set, every SMS (sign-in codes, staff 2-step codes, notifications)
# goes through Sailup; without it, texts are only logged. The sender ID must be the
# one approved in the Sailup dashboard (max 11 characters).
SAILUP_API_KEY = env("SAILUP_API_KEY", default="")
SAILUP_SENDER_ID = env("SAILUP_SENDER_ID", default="Ekatostore")
SAILUP_WEBHOOK_SECRET = env("SAILUP_WEBHOOK_SECRET", default="")
SAILUP_API_BASE = env("SAILUP_API_BASE", default="https://api.sailup.io/v1")

# Twilio: SMS to numbers OUTSIDE Ghana (apps/common/sms.py routes +233 to Sailup).
# Which countries may receive codes: Ops -> Settings -> Notifications (otp_allowed_countries).
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID", default="")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN", default="")
TWILIO_MESSAGING_SERVICE_SID = env("TWILIO_MESSAGING_SERVICE_SID", default="")
TWILIO_FROM_NUMBER = env("TWILIO_FROM_NUMBER", default="")
TWILIO_STATUS_CALLBACK_URL = env("TWILIO_STATUS_CALLBACK_URL",
                                 default="https://api.ekatostore.com/api/v1/notifications/webhooks/twilio/")
FRONTEND_STAFF_URL = env("FRONTEND_STAFF_URL", default="http://localhost:3000")

# --- Paystack (Phase 5) --------------------------------------------------
PAYSTACK_SECRET_KEY = env("PAYSTACK_SECRET_KEY", default="")
PAYSTACK_PUBLIC_KEY = env("PAYSTACK_PUBLIC_KEY", default="")
PAYSTACK_BASE_URL = env("PAYSTACK_BASE_URL", default="https://api.paystack.co")
PAYSTACK_CALLBACK_URL = env("PAYSTACK_CALLBACK_URL", default="")

# --- Cloudinary image storage (signed direct uploads) --------------------
CLOUDINARY_CLOUD_NAME = env("CLOUDINARY_CLOUD_NAME", default="")
CLOUDINARY_API_KEY = env("CLOUDINARY_API_KEY", default="")
CLOUDINARY_API_SECRET = env("CLOUDINARY_API_SECRET", default="")
CLOUDINARY_UPLOAD_FOLDER = env("CLOUDINARY_UPLOAD_FOLDER", default="ekatostore")

# Public storefront origin — used to build short share links / fliers.
PUBLIC_SHOP_URL = env("PUBLIC_SHOP_URL", default="https://ekatostore.com")
VAT_RATE_PERCENT = 15  # included in price; snapshot on the order

# --- Refund policy (Phase 7) ---------------------------------------------
REFUND_SLA_WORKING_DAYS = 5
REFUND_MAX_ATTEMPTS = 2
REFUND_RETRY_HOURS = 24
REFUND_ESCALATE_DAYS_BEFORE_DUE = 1

# --- Celery beat schedule (Phase 7) --------------------------------------
# The schedule's "last run" lives in the database, not a file: a deploy starts on
# a fresh disk, and with a file every daily job ran again on each deploy.
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_BEAT_SCHEDULE = {
    "check-unmatched-manual-payments": {
        "task": "apps.finance.tasks.check_unmatched_manual_payments",
        "schedule": crontab(hour=10, minute=0),
    },
    "sweep-cancellations": {
        "task": "apps.finance.tasks.sweep_cancellations",
        "schedule": crontab(minute="*"),
    },
    "check-refund-spike": {
        "task": "apps.finance.tasks.check_refund_spike",
        "schedule": crontab(minute=30),
    },
    "check-paystack-balance": {
        "task": "apps.finance.tasks.check_paystack_balance",
        "schedule": crontab(minute=15),
    },
    "check-processing-refunds": {
        # Refunds still "processing" an hour after sending: ask Paystack (missed webhook).
        "task": "apps.finance.tasks.check_processing_refunds",
        "schedule": crontab(minute=20),
    },
    "daily-refund-batch": {
        "task": "apps.finance.tasks.daily_refund_batch",
        "schedule": crontab(hour=9, minute=0),  # 09:00 GMT
    },
    # The only automatic refund retry. Hourly; which refunds qualify (temporary
    # failures, retry time passed, not taken over by staff) is decided in
    # apps.finance.services.retry_failed_refunds. Keep keys unique: a repeated key
    # silently replaces the earlier entry (that's how this job was lost before).
    "retry-failed-refunds": {
        "task": "apps.finance.tasks.retry_failed_refunds",
        "schedule": crontab(minute=20),
    },
    "escalate-overdue-refunds": {
        "task": "apps.finance.tasks.escalate_overdue_refunds",
        "schedule": crontab(hour=8, minute=0),
    },
    "drain-outbox": {
        "task": "apps.notifications.tasks.drain_outbox_task",
        "schedule": crontab(minute="*"),  # every minute
    },
    "po-overdue-alerts": {
        "task": "apps.notifications.tasks.po_overdue_alerts_task",
        "schedule": crontab(hour=8, minute=0),
    },
    "float-cover-alert": {
        "task": "apps.notifications.tasks.float_cover_alert_task",
        "schedule": crontab(hour=8, minute=5),
    },
    "expire-product-requests": {
        "task": "apps.notifications.tasks.expire_product_requests_task",
        "schedule": crontab(hour=3, minute=0),
    },
    "purge-staff-alerts": {
        "task": "apps.notifications.tasks.purge_staff_alerts_task",
        "schedule": crontab(hour=2, minute=30),
    },
    "close-due-campaigns": {
        "task": "apps.campaigns.tasks.close_due_campaigns_task",
        "schedule": crontab(minute="*/5"),
    },
}

# --- Engagement (Phase 8) ------------------------------------------------
REFERRAL_CREDIT_AMOUNT = 30

# --- Brute-force lockout (django-axes) — protects the Django admin login ----
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1  # hours
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]

# --- Content Security Policy (django-csp) ---------------------------------
CONTENT_SECURITY_POLICY = {
    "DIRECTIVES": {
        "default-src": ["'self'"],
        "script-src": ["'self'", "'unsafe-inline'", "cdn.jsdelivr.net"],
        "style-src": ["'self'", "'unsafe-inline'", "cdn.jsdelivr.net"],
        "img-src": ["'self'", "data:", "cdn.jsdelivr.net"],
        "font-src": ["'self'", "data:", "cdn.jsdelivr.net"],
        "connect-src": ["'self'"],
        "frame-ancestors": ["'none'"],
    },
}

# --- Field-level encryption at rest --------------------------------------
# Comma-separated Fernet keys; the first encrypts, any decrypts (rotation).
# Empty -> the app falls back to an insecure dev key (prod refuses to boot).
FIELD_ENCRYPTION_KEYS = env.list("FIELD_ENCRYPTION_KEYS", default=[])

# --- Client IP, device & IP location ---------------------------------------
# Only these peers may tell us the real client IP (X-Forwarded-For / X-Real-IP)
# and user agent (X-Forwarded-User-Agent). Put the Next.js BFF / load balancer
# addresses here (CIDR allowed). Anyone else's forwarded headers are ignored.
TRUSTED_PROXY_IPS = env.list("TRUSTED_PROXY_IPS", default=["127.0.0.1", "::1"])
# Local IP-location database (.mmdb). Fill it with:  python manage.py update_geoip
GEOIP_DB_PATH = env("GEOIP_DB_PATH", default=str(BASE_DIR / "var" / "geoip" / "city.mmdb"))
GEOIP_PROVIDER = env("GEOIP_PROVIDER", default="dbip")          # dbip | maxmind
# Network provider ("MTN", "Telecel"...) shown next to the country; same providers, same command.
GEOIP_ASN_DB_PATH = env("GEOIP_ASN_DB_PATH", default=str(BASE_DIR / "var" / "geoip" / "asn.mmdb"))
MAXMIND_LICENSE_KEY = env("MAXMIND_LICENSE_KEY", default="")

# --- Customer auth -----------------------------------------------------------
# Google sign-in: the OAuth client IDs whose ID tokens we accept (web, Android, iOS).
GOOGLE_OAUTH_CLIENT_IDS = env.list("GOOGLE_OAUTH_CLIENT_IDS", default=[])
# Android WebOTP / SMS autofill: the shop host for this environment, e.g.
# shop.ekatostore.com. When set, code SMSes end with "@<host> #<code>".
OTP_WEB_OTP_HOST = env("OTP_WEB_OTP_HOST", default="")

# --- Cloudflare Turnstile (code-sending challenge) ----------------------------
TURNSTILE_SECRET_KEY = env("TURNSTILE_SECRET_KEY", default="")   # empty = challenge off
TURNSTILE_SITE_KEY = env("TURNSTILE_SITE_KEY", default="")       # public; echoed in 428s and shop/config
# Hostnames a token may come from, e.g. ekatostore.com,www.ekatostore.com (empty = don't check)
TURNSTILE_HOSTNAMES = env.list("TURNSTILE_HOSTNAMES", default=[])
