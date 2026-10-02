"""My account (ops/me/...): profile, password, 2FA, notification prefs, login history."""
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import security, services
from .auth import StaffTokenAuthentication
from .models import StaffLoginAttempt, StaffSession, StaffUser
from .permissions import IsStaff, has_area_permission
from .views_auth import _session_payload, mask_phone
from apps.accounts.enums import Language as LanguageChoice   # labelled: matches LanguageEnum in the API docs
from apps.common.links import staff_link

BACKUP_CODES_TOTAL = 10
EMAIL_SALT = "staff-email-change"

# alert key -> (area the role must view, team-default setting key or None, money/security)
ALERTS = {  # noqa: E501
    "target_reached": ("campaigns", "staff_alert_target_reached", False),
    "closing_below_target": ("campaigns", None, False),
    "campaign_failed": ("campaigns", None, False),
    "moq_action": ("purchase_orders", None, False),
    "po_overdue": ("purchase_orders", "staff_alert_po_overdue", False),
    "shipment_exception": ("shipments", None, False),
    "refund_overdue": ("refunds_payouts", "staff_alert_refund_overdue", True),
    "payout_failed": ("refunds_payouts", None, True),
    "float_cover": ("ledger_finance", "staff_alert_float_cover", True),
    "recon_unmatched": ("ledger_finance", None, True),
    "support_message": ("messaging", None, False),
    "mentioned": (None, None, False),
    "new_sign_in": (None, None, True),
}
ROLE_TOKENS = {"Owner": "owner", "Ops manager": "ops", "Finance": "finance",
               "Support": "support", "Warehouse": "warehouse"}
CHANNELS = ("badge", "email", "push", "sms")


def _team_default(staff, setting_value):
    """'<how>:<roles>' -> {badge, email, push, sms} for this person."""
    off = {c: False for c in CHANNELS}
    if not setting_value or setting_value == "off" or ":" not in setting_value:
        return {**off, "badge": True} if setting_value is None else off
    how, roles = setting_value.split(":", 1)
    token = ROLE_TOKENS.get(staff.role_name or "", (staff.role_name or "").lower())
    if roles != "all" and token not in roles.split(","):
        return off
    return {**off, "badge": "badge" in how, "email": "email" in how}


def _visible_alerts(staff):
    return [k for k, (area, _, _) in ALERTS.items()
            if area is None or has_area_permission(staff, area, "view")]


def default_prefs(staff):
    from apps.platform.services import get_settings
    team = get_settings("notifications")
    alerts = {}
    for key in _visible_alerts(staff):
        _area, setting, _money = ALERTS[key]
        alerts[key] = _team_default(staff, team.get(setting) if setting else None)
    alerts.get("new_sign_in", {})["email"] = True
    return {"channels": {"email": True, "push": True, "sms": False}, "alerts": alerts,
            "digest": {"enabled": bool(team.get("daily_digest_enabled", True)),
                       "time": team.get("daily_digest_time", "07:00"), "days": "weekdays"},
            "quiet_hours": {"enabled": True, "start": team.get("quiet_hours_start", "21:00"),
                            "end": team.get("quiet_hours_end", "07:00")},
            "is_default": True}


def effective_prefs(staff):
    base = default_prefs(staff)
    saved = staff.notification_prefs or {}
    if not saved:
        return base
    out = {"channels": {**base["channels"], **saved.get("channels", {})},
           "alerts": {k: {**base["alerts"][k], **saved.get("alerts", {}).get(k, {})}
                      for k in base["alerts"]},
           "digest": {**base["digest"], **saved.get("digest", {})},
           "quiet_hours": {**base["quiet_hours"], **saved.get("quiet_hours", {})},
           "is_default": False}
    if "new_sign_in" in out["alerts"]:
        out["alerts"]["new_sign_in"]["email"] = True      # always emailed
    out["money_and_security_ignore_quiet_hours"] = [k for k, v in ALERTS.items() if v[2]]
    return out


def _account(staff, request):
    active = StaffSession.objects.filter(staff=staff, revoked_at__isnull=True,
                                         expires_at__gt=timezone.now()).order_by("-last_active_at")
    method = (staff.two_factor_method if staff.two_factor_enabled else "none")
    return {
        "full_name": staff.full_name, "email": staff.email, "avatar_url": staff.avatar_url or None,
        "pending_email": staff.pending_email or None, "phone": staff.phone,
        "role": staff.role_name, "language": staff.language, "timezone": staff.time_zone,
        "password_changed_at": staff.password_changed_at,
        "two_factor": {
            "method": method, "active": staff.two_factor_enabled,
            "backup_codes_remaining": staff.backup_codes.filter(used_at__isnull=True).count(),
            "backup_codes_total": BACKUP_CODES_TOTAL,
            "recovery_phone": mask_phone(staff.phone_2fa) if staff.phone_2fa else None,
            "required": bool(staff.role_id and staff.role.requires_2fa)},
        "sessions": _session_payload(active, getattr(request, "auth_session", None)),
    }


class _AccountIn(serializers.Serializer):
    full_name = serializers.CharField(required=False, max_length=120)
    email = serializers.EmailField(required=False)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    language = serializers.ChoiceField(choices=LanguageChoice.choices, required=False)
    timezone = serializers.CharField(required=False, max_length=40)
    avatar_url = serializers.CharField(required=False, allow_blank=True, max_length=500,
                                       help_text="From platform/uploads/sign {folder: avatars}; '' removes it.")
    def validate_timezone(self, v):
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise serializers.ValidationError("Unknown time zone.") from exc
        return v


class _Base(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]


class MyAccountView(_Base):
    @extend_schema(tags=["My account"], summary="My profile & security", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(_account(request.user, request))

    @extend_schema(tags=["My account"], summary="Update my profile", request=_AccountIn, responses=OpenApiTypes.OBJECT)
    def patch(self, request):
        ser = _AccountIn(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        d, me = ser.validated_data, request.user
        fields = []
        for k, attr in (("full_name", "full_name"), ("phone", "phone"),
                        ("language", "language"), ("timezone", "time_zone")):
            if k in d:
                setattr(me, attr, d[k])
                fields.append(attr)
        if "avatar_url" in d:
            from .avatars import clean_avatar_url
            me.avatar_url = clean_avatar_url(d["avatar_url"], kind="staff", person_id=me.id)
            fields.append("avatar_url")
        new_email = d.get("email", "").lower()
        if new_email and new_email != me.email:
            if StaffUser.objects.filter(email=new_email).exclude(id=me.id).exists():
                raise ValidationError({"email": ["Another account uses this email."]})
            me.pending_email = new_email
            fields.append("pending_email")
            token = services.make_signed_token({"sid": str(me.id), "email": new_email},
                                               salt=EMAIL_SALT)
            from apps.common import emails
            from apps.common.mailer import send_branded
            send_branded(new_email, emails.staff_confirm_new_email(
                new_email, staff_link(f"/confirm-email?token={token}")), tags={"type": "staff_confirm_email"})
        if fields:
            me.save(update_fields=fields)
        return Response(_account(me, request))


class ConfirmEmailView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["My account"], summary="Confirm an email change (link token)", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        data = services.read_signed_token(str(request.data.get("token", "")), salt=EMAIL_SALT,
                                          max_age=24 * 3600)
        me = StaffUser.objects.filter(id=(data or {}).get("sid")).first() if data else None
        if not me or me.pending_email != data.get("email"):
            raise ValidationError({"token": ["This link is invalid or has expired."]})
        if StaffUser.objects.filter(email=me.pending_email).exclude(id=me.id).exists():
            raise ValidationError({"email": ["Another account uses this email."]})
        old = me.email
        me.email, me.pending_email = me.pending_email, ""
        me.save(update_fields=["email", "pending_email"])
        from apps.common import emails
        from apps.common.mailer import send_branded
        send_branded(old, emails.staff_email_changed(me.email), tags={"type": "staff_email_changed"})
        return Response({"detail": "Email updated.", "email": me.email})


class _PasswordIn(serializers.Serializer):
    current_password = serializers.CharField()
    new_password = serializers.CharField(min_length=12)


class ChangePasswordView(_Base):
    @extend_schema(tags=["My account"], summary="Change my password", request=_PasswordIn, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _PasswordIn(data=request.data)
        ser.is_valid(raise_exception=True)
        me = request.user
        if not me.check_password(ser.validated_data["current_password"]):
            raise ValidationError({"current_password": ["That isn't your current password."]})
        try:
            validate_password(ser.validated_data["new_password"], me)
        except DjangoValidationError as exc:
            raise ValidationError({"new_password": list(exc.messages)}) from exc
        me.set_password(ser.validated_data["new_password"])
        me.password_changed_at = timezone.now()
        me.save(update_fields=["password", "password_changed_at"])
        current = getattr(request, "auth_session", None)
        others = StaffSession.objects.filter(staff=me, revoked_at__isnull=True)
        if current is not None:
            others = others.exclude(id=current.id)
        revoked = others.update(revoked_at=timezone.now())
        from apps.common import emails
        from apps.common.mailer import send_branded
        send_branded(me.email, emails.staff_password_changed(
            timezone.localtime().strftime("%d %b %Y, %H:%M"), staff_link("/account"), others_signed_out=revoked),
            tags={"type": "staff_password_changed"})
        return Response({"detail": "Password changed.", "sessions_revoked": revoked})


class BackupCodesView(_Base):
    @extend_schema(tags=["My account"], summary="New backup codes (old ones stop working)",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        codes = services.generate_backup_codes(request.user, BACKUP_CODES_TOTAL)
        return Response({"codes": codes})


class _MethodIn(serializers.Serializer):
    method = serializers.ChoiceField(choices=["authenticator", "sms"])
    phone_2fa = serializers.CharField(required=False, allow_blank=True, max_length=20)


class TwoFactorMethodView(_Base):
    @extend_schema(tags=["My account"], summary="Switch 2FA method",
                   description="authenticator: returns {secret, otpauth_url}; confirm with "
                               "ops/me/2fa/verify/. sms: switches at once (needs a 2FA phone).",
                   request=_MethodIn, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _MethodIn(data=request.data)
        ser.is_valid(raise_exception=True)
        me = request.user
        if ser.validated_data["method"] == "authenticator":
            secret = security.new_totp_secret()
            me.totp_pending_secret = secret
            me.save(update_fields=["totp_pending_secret"])
            return Response({"method": "authenticator", "secret": secret,
                             "otpauth_url": security.otpauth_url(secret, me.email),
                             "confirm_with": "POST ops/me/2fa/verify/ {code}"})
        phone = ser.validated_data.get("phone_2fa") or me.phone_2fa
        if not phone:
            raise ValidationError({"phone_2fa": ["A phone number is required for SMS codes."]})
        me.phone_2fa, me.two_factor_method, me.two_factor_enabled = phone, "sms", True
        me.totp_secret = ""
        me.save(update_fields=["phone_2fa", "two_factor_method", "two_factor_enabled",
                               "totp_secret"])
        return Response(_account(me, request)["two_factor"])


class TwoFactorVerifyView(_Base):
    @extend_schema(tags=["My account"], summary="Confirm the authenticator app", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        me = request.user
        if not me.totp_pending_secret:
            raise ValidationError({"code": ["Start authenticator setup first."]})
        if not security.verify_totp(me.totp_pending_secret, str(request.data.get("code", ""))):
            raise ValidationError({"code": ["That code is incorrect."]})
        me.totp_secret, me.totp_pending_secret = me.totp_pending_secret, ""
        me.two_factor_method, me.two_factor_enabled = "authenticator", True
        me.save(update_fields=["totp_secret", "totp_pending_secret", "two_factor_method",
                               "two_factor_enabled"])
        out = {"two_factor": _account(me, request)["two_factor"]}
        if out["two_factor"]["backup_codes_remaining"] == 0:
            out["backup_codes"] = services.generate_backup_codes(me, BACKUP_CODES_TOTAL)
        return Response(out)


class MyNotificationsView(_Base):
    @extend_schema(tags=["My account"], summary="My alert routing", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(effective_prefs(request.user))

    @extend_schema(tags=["My account"], summary="Save my alert routing", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def put(self, request):
        d = request.data if isinstance(request.data, dict) else {}
        allowed = set(_visible_alerts(request.user))
        errors = {}
        ch = d.get("channels", {})
        if set(ch) - {"email", "push", "sms"}:
            errors["channels"] = ["Use email, push, sms."]
        al = d.get("alerts", {})
        if set(al) - allowed:
            errors["alerts"] = [f"Unknown or not allowed: {', '.join(sorted(set(al) - allowed))}."]
        for v in al.values():
            if not isinstance(v, dict) or set(v) - set(CHANNELS):
                errors["alerts"] = ["Each alert is {badge, email, push, sms} booleans."]
        dg = d.get("digest", {})
        if dg.get("days") and dg["days"] not in ("weekdays", "daily"):
            errors["digest"] = ["days: weekdays or daily."]
        for key, obj in (("digest", dg), ("quiet_hours", d.get("quiet_hours", {}))):
            for f in ("time", "start", "end"):
                val = obj.get(f)
                if val and not (len(val) == 5 and val[2] == ":" and val.replace(":", "").isdigit()
                                and int(val[:2]) < 24 and int(val[3:]) < 60):
                    errors[key] = [f"{f}: use HH:MM."]
        if errors:
            raise ValidationError(errors)
        prefs = {"channels": ch, "alerts": al, "digest": dg,
                 "quiet_hours": d.get("quiet_hours", {})}
        request.user.notification_prefs = prefs
        request.user.save(update_fields=["notification_prefs"])
        return Response(effective_prefs(request.user))


class LoginHistoryView(_Base):
    @extend_schema(tags=["My account"], summary="My sign-in history", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        try:
            days = max(1, min(365, int(request.query_params.get("days", 30))))
        except ValueError:
            days = 30
        since = timezone.now() - timedelta(days=days)
        rows = StaffLoginAttempt.objects.filter(staff=request.user, at__gte=since)[:500]
        from .clientinfo import describe_device
        out = []
        for r in rows:
            dev = describe_device(r.user_agent)
            out.append({"id": r.id, "at": r.at, "user_agent": r.user_agent,
                        "device": dev["label"], "device_info": dev, "ip": r.ip,
                        "location": r.location or security.location_for(r.ip),
                        "country_code": r.country_code or None,
                        "method": r.method, "result": r.result})
        return Response(out)
