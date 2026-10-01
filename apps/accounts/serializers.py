"""Request/response serializers for the auth flows."""
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .enums import ContactChannel, Language


# --- Shared ---------------------------------------------------------------
class SessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    ip = serializers.IPAddressField(allow_null=True)
    user_agent = serializers.CharField(allow_blank=True)
    last_active_at = serializers.DateTimeField()
    created_at = serializers.DateTimeField()
    current = serializers.BooleanField()


class _PasswordField(serializers.CharField):
    def __init__(self, **kw):
        kw.setdefault("write_only", True)
        kw.setdefault("style", {"input_type": "password"})
        kw.setdefault("min_length", 10)
        super().__init__(**kw)


def _validate_pw(value):
    validate_password(value)
    return value


# --- Staff ----------------------------------------------------------------
class StaffLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class StaffTwoFactorSerializer(serializers.Serializer):
    pre_auth_token = serializers.CharField()
    code = serializers.CharField(max_length=32)


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class StaffResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField()
    new_password = _PasswordField()

    def validate_new_password(self, v):
        return _validate_pw(v)


class TwoFAResendSerializer(serializers.Serializer):
    pre_auth_token = serializers.CharField()


class InviteCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    role_id = serializers.UUIDField()


class InviteAcceptSerializer(serializers.Serializer):
    token = serializers.CharField()
    full_name = serializers.CharField(max_length=120)
    password = _PasswordField()
    phone_2fa = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_password(self, v):
        return _validate_pw(v)


class TwoFAEnableSerializer(serializers.Serializer):
    phone_2fa = serializers.CharField(max_length=20)


# --- Customer -------------------------------------------------------------
class CustomerSignupSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=120)
    phone = serializers.CharField(max_length=20)
    momo_payout_number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    password = _PasswordField(required=False, allow_blank=True)
    preferred_channel = serializers.ChoiceField(
        choices=ContactChannel.choices, required=False, default=ContactChannel.SMS)
    language = serializers.ChoiceField(
        choices=Language.choices, required=False, default=Language.EN)
    referral_code = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_password(self, v):
        if v:
            _validate_pw(v)
        return v


class CustomerPasswordLoginSerializer(serializers.Serializer):
    identifier = serializers.CharField(help_text="phone or email")
    password = serializers.CharField(write_only=True)


class PhoneSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)


class OtpVerifySerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    code = serializers.CharField(max_length=8)


class CustomerResetConfirmSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    code = serializers.CharField(max_length=8)
    new_password = _PasswordField()

    def validate_new_password(self, v):
        return _validate_pw(v)
