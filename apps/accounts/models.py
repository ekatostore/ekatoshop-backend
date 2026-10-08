"""
Identity & Access models (Phase 1a).

Staff are the Django-auth users (AUTH_USER_MODEL) governed by an editable
Role -> RolePermission matrix. Customers are a separate phone-first identity
with their own credentials, authenticated in Phase 1b. Sessions and the
authentication endpoints/flows also arrive in Phase 1b.
"""
import uuid

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils import timezone

from apps.common.fields import EncryptedTextField
from apps.common.models import TimeStampedUUIDModel

from . import enums
from .managers import CustomerManager, StaffUserManager


# --------------------------------------------------------------------------
# Roles & permission matrix
# --------------------------------------------------------------------------
class Role(TimeStampedUUIDModel):
    name = models.CharField(max_length=40, unique=True)
    is_system = models.BooleanField(default=False)
    description = models.CharField(max_length=255, blank=True)
    # Hard money guard: only roles with this flag may create/approve refunds &
    # payouts or approve ledger actions, whatever the matrix says.
    can_move_money = models.BooleanField(default=False)
    requires_2fa = models.BooleanField(default=False)

    class Meta(TimeStampedUUIDModel.Meta):
        pass

    def __str__(self):
        return self.name


class RolePermission(TimeStampedUUIDModel):
    """One row per (role, area). Absence of a row = no permission in that area."""

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="permissions")
    area = models.CharField(max_length=30, choices=enums.PermissionArea.choices)
    can_view = models.BooleanField(default=False)
    can_create = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_approve = models.BooleanField(default=False)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["role", "area"], name="uniq_role_area"),
        ]

    def __str__(self):
        return f"{self.role.name}:{self.area}"


# --------------------------------------------------------------------------
# Staff identity
# --------------------------------------------------------------------------
class StaffUser(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=120, blank=True)
    avatar_url = models.URLField(max_length=500, blank=True, default="")   # '' = initials

    role = models.ForeignKey(
        Role, on_delete=models.PROTECT, null=True, blank=True, related_name="staff",
    )
    phone_2fa = models.CharField(max_length=20, blank=True)
    two_factor_enabled = models.BooleanField(default=False)
    two_factor_method = models.CharField(max_length=16, default="sms")   # sms | authenticator
    totp_secret = EncryptedTextField(blank=True, default="")
    totp_pending_secret = EncryptedTextField(blank=True, default="")
    phone = models.CharField(max_length=20, blank=True)
    language = models.CharField(max_length=4, default="en")               # en | tw
    # not named `timezone`: that would shadow django.utils.timezone in this class body
    time_zone = models.CharField(max_length=40, default="Africa/Accra")
    password_changed_at = models.DateTimeField(null=True, blank=True)
    pending_email = models.EmailField(blank=True)
    notification_prefs = models.JSONField(default=dict, blank=True)
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)  # Django-admin access
    date_joined = models.DateTimeField(default=timezone.now)

    objects = StaffUserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        verbose_name = "staff user"
        verbose_name_plural = "staff users"

    def __str__(self):
        return self.email

    @property
    def role_name(self):
        return self.role.name if self.role_id else None


class TwoFactorBackupCode(TimeStampedUUIDModel):
    staff = models.ForeignKey(
        StaffUser, on_delete=models.CASCADE, related_name="backup_codes",
    )
    code_hash = models.CharField(max_length=128)
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"backup:{self.staff_id}"


class StaffInvitation(TimeStampedUUIDModel):
    email = models.EmailField()
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="invitations")
    token = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        StaffUser, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sent_invitations",
    )
    status = models.CharField(
        max_length=12, choices=enums.InvitationStatus.choices,
        default=enums.InvitationStatus.INVITED,
    )
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    def is_valid(self):
        return (
            self.status == enums.InvitationStatus.INVITED
            and self.expires_at > timezone.now()
        )

    def __str__(self):
        return f"invite:{self.email}"


# --------------------------------------------------------------------------
# Customer identity (phone-first; not a Django auth user)
# --------------------------------------------------------------------------
class Customer(TimeStampedUUIDModel):
    full_name = models.CharField(max_length=120, blank=True)
    avatar_url = models.URLField(max_length=500, blank=True, default="")   # '' = initials
    phone = models.CharField(max_length=20, unique=True)  # E.164, normalised on save
    phone_verified = models.BooleanField(default=False)
    # How the account was confirmed: "sms" (the phone, by text) or "email" (countries we
    # can't text - the phone number is then a contact number, not confirmed).
    verified_via = models.CharField(max_length=8, default="sms", choices=[("sms", "Text message"), ("email", "Email")])
    email = models.EmailField(blank=True, default="")
    password = models.CharField(max_length=128, blank=True)  # optional (OTP-only ok)

    momo_payout_number = EncryptedTextField(blank=True, default="")
    # Protected payout number (apps/accounts/payout.py): a new number can't be paid to until
    # payout_hold_until; a name mismatch needs Ops review; "Lock my account" freezes payouts.
    payout_set_at = models.DateTimeField(null=True, blank=True)
    payout_hold_until = models.DateTimeField(null=True, blank=True)
    payout_needs_review = models.BooleanField(default=False)
    payouts_frozen = models.BooleanField(default=False)
    paystack_recipient_code = EncryptedTextField(blank=True, default="")

    preferred_channel = models.CharField(
        max_length=10, choices=enums.ContactChannel.choices,
        default=enums.ContactChannel.SMS,
    )
    language = models.CharField(
        max_length=8, choices=enums.Language.choices, default=enums.Language.EN,
    )
    referral_code = models.CharField(max_length=12, unique=True)
    wallet_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_suspended = models.BooleanField(default=False)
    last_login = models.DateTimeField(null=True, blank=True)
    # password sign-in lockout (code sign-in is never blocked and clears it)
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    # email is only used for codes once verified by link
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    google_sub = models.CharField(max_length=64, null=True, blank=True, unique=True)
    # consent at sign-up
    terms_version = models.CharField(max_length=20, blank=True)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    terms_accepted_ip = models.GenericIPAddressField(null=True, blank=True)
    marketing_whatsapp_opt_in = models.BooleanField(default=False)
    marketing_opt_in_at = models.DateTimeField(null=True, blank=True)
    reset_nonce = models.CharField(max_length=32, blank=True)   # single-use reset_token
    show_in_buyer_lists = models.BooleanField(default=True)     # "Ama K." on Buyers tabs
    notification_prefs = models.JSONField(default=dict, blank=True)  # {moq_reached, shipping_updates, closing_soon}
    pending_phone = models.CharField(max_length=20, blank=True)     # change-phone in progress

    objects = CustomerManager()

    class Meta(TimeStampedUUIDModel.Meta):
        pass

    def __str__(self):
        return f"{self.full_name or self.phone}"

    # Password handling (mirrors Django's API without being an auth user).
    def set_password(self, raw_password):
        self.password = make_password(raw_password) if raw_password else ""

    def check_password(self, raw_password):
        if not self.password:
            return False
        return check_password(raw_password, self.password)

    def has_usable_password(self):
        return bool(self.password)

    # Principal flags so DRF treats an authenticated customer as a user.
    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False


# --------------------------------------------------------------------------
# Verification / OTP (used by the auth flows in Phase 1b)
# --------------------------------------------------------------------------
class VerificationCode(TimeStampedUUIDModel):
    subject = models.CharField(max_length=254, db_index=True)  # phone or email
    purpose = models.CharField(max_length=12, choices=enums.VerificationPurpose.choices)
    code_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        indexes = [models.Index(fields=["subject", "purpose"])]

    def __str__(self):
        return f"otp:{self.subject}:{self.purpose}"


# --------------------------------------------------------------------------
# Sessions (opaque token auth; device list + revoke). Phase 1b.
# --------------------------------------------------------------------------
class _SessionBase(TimeStampedUUIDModel):
    token_hash = models.CharField(max_length=64, unique=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    location = models.CharField(max_length=120, blank=True)      # "Ghana · MTN"
    country_code = models.CharField(max_length=2, blank=True)
    last_active_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    idle_ttl_seconds = models.PositiveIntegerField(null=True, blank=True)  # "keep me signed in" off
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        abstract = True

    def is_active(self):
        return self.revoked_at is None and self.expires_at > timezone.now()


class StaffSession(_SessionBase):
    staff = models.ForeignKey(
        StaffUser, on_delete=models.CASCADE, related_name="sessions",
    )

    def __str__(self):
        return f"staff-session:{self.staff_id}"


class CustomerSession(_SessionBase):
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="sessions",
    )
    # Confirmed with a code on this device (checkout step-up, apps/accounts/stepup.py).
    step_up_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"customer-session:{self.customer_id}"


class StaffLoginAttempt(models.Model):
    """Every staff sign-in attempt, successful or not (My account → Sessions)."""

    id = models.BigAutoField(primary_key=True)
    staff = models.ForeignKey(StaffUser, on_delete=models.CASCADE, null=True, blank=True,
                              related_name="login_attempts")
    email = models.CharField(max_length=254, blank=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    location = models.CharField(max_length=120, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    method = models.CharField(max_length=16)   # password_2fa|password|backup_code|invite|reset
    result = models.CharField(max_length=16)   # success|failed_password|failed_2fa|blocked

    class Meta:
        ordering = ("-at",)


class OtpSendLog(models.Model):
    """Every code sent to a customer, for per-number / per-IP / daily caps."""

    id = models.BigAutoField(primary_key=True)
    phone = models.CharField(max_length=20, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    channel = models.CharField(max_length=8, default="sms")      # sms | email
    purpose = models.CharField(max_length=16)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["phone", "created_at"], name="otpsend_phone_idx"),
                   models.Index(fields=["ip", "created_at"], name="otpsend_ip_idx")]
