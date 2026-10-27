"""Authentication endpoints (Phase 1b) for staff and customers."""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from apps.common.throttles import ScopedRateThrottle
from rest_framework.views import APIView

from apps.common.links import staff_link
from apps.common.errors import api_error
from apps.common.responses import (
    BackupCodesResponse,
    CustomerMeResponse,
    DetailResponse,
    ErrorResponse,
    InvitePreviewResponse,
    OtpSentResponse,
    PhoneEntryResponse,
    ResetConfirmResponse,
    RevokeOthersResponse,
    SignupResponse,
    StaffLoginResponse,
    StaffMeResponse,
    TokenResponse,
)

from . import notifications, security, serializers, services
from .auth import (
    CustomerTokenAuthentication,
    StaffTokenAuthentication,
    create_customer_session,
    create_staff_session,
    revoke_others,
)
from .enums import InvitationStatus, VerificationPurpose
from .models import (
    Customer,
    CustomerSession,
    Role,
    StaffInvitation,
    StaffSession,
    StaffUser,
)
from .permissions import IsCustomer, IsStaff, RoleAreaPermission, staff_permissions
from .services import OTPResult


def mask_phone(phone):
    """"+233245551412" -> "024 •• •• 412" (best-effort, Ghana-friendly)."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("233") and len(digits) >= 12:
        local = "0" + digits[3:]
    else:
        local = digits
    if len(local) < 6:
        return local
    return f"{local[:3]} •• •• {local[-3:]}"


def _otp_error(outcome):
    """Map an OtpOutcome to a structured error response."""
    if outcome == OTPResult.EXPIRED:
        return api_error("code_expired", "That code has expired. Request a new one.", 400)
    if outcome == OTPResult.LOCKED:
        return api_error("code_locked", "Too many attempts. Try again shortly.", 429,
                         retry_after=getattr(outcome, "retry_after", 0))
    if outcome == OTPResult.NOT_FOUND:
        return api_error("no_challenge", "No active code. Request a new one.", 400)
    return api_error("invalid_code", "That code is incorrect.", 400,
                     attempts_remaining=getattr(outcome, "attempts_remaining", 0))


def _client_fields(s):
    """device / location for a session row. Rows created before IP location was
    configured are located now and saved, so each IP is looked up once."""
    from .clientinfo import describe_device, locate
    dev = describe_device(s.user_agent)
    loc = None
    if s.location:
        loc = {"label": s.location, "country_code": s.country_code or None}
    elif s.ip:
        found = locate(s.ip)
        if found:
            loc = found
            type(s).objects.filter(pk=s.pk).update(location=found["label"][:120],
                                                   country_code=found["country_code"] or "")
    return {"device": dev["label"], "device_info": dev,
            "location": loc["label"] if loc else None, "location_info": loc}


def _session_payload(sessions, current):
    out = []
    for s in sessions:
        out.append(serializers.SessionSerializer({
            "id": s.id, "ip": s.ip, "user_agent": s.user_agent,
            "last_active_at": s.last_active_at, "created_at": s.created_at,
            "current": bool(current) and s.token_hash == current.token_hash,
        }).data | _client_fields(s))
    return out


# =========================== STAFF =======================================
@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Staff login (step 1)",
                       request=serializers.StaffLoginSerializer,
                       responses={200: StaffLoginResponse, 400: ErrorResponse, 429: ErrorResponse}),
)
class StaffLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = serializers.StaffLoginSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        email = ser.validated_data["email"].lower()
        password = ser.validated_data["password"]

        staff = StaffUser.objects.filter(email=email, is_active=True).first()
        if staff and staff.locked_until and staff.locked_until > timezone.now():
            security.record_attempt(request, staff=staff, method="password", result="blocked")
            retry = int((staff.locked_until - timezone.now()).total_seconds())
            return api_error("account_locked", "Account temporarily locked.",
                             status.HTTP_429_TOO_MANY_REQUESTS, retry_after=retry,
                             locked_until=staff.locked_until.isoformat())
        if not staff or not staff.check_password(password):
            remaining = 5
            if staff:
                staff.failed_login_count += 1
                if staff.failed_login_count >= 5:
                    staff.locked_until = timezone.now() + timezone.timedelta(minutes=15)
                staff.save(update_fields=["failed_login_count", "locked_until"])
                remaining = max(0, 5 - staff.failed_login_count)
            security.record_attempt(request, staff=staff, email=email, method="password",
                                    result="failed_password")
            return api_error("invalid_credentials", "Invalid email or password.",
                             status.HTTP_400_BAD_REQUEST, attempts_remaining=remaining)

        if staff.failed_login_count or staff.locked_until:
            staff.failed_login_count = 0
            staff.locked_until = None
            staff.save(update_fields=["failed_login_count", "locked_until"])

        if staff.two_factor_enabled and staff.two_factor_method == "authenticator" \
                and staff.totp_secret:
            token = services.make_signed_token({"sid": str(staff.id)}, salt="staff-2fa")
            return Response({"twofa_required": True, "pre_auth_token": token,
                             "method": "authenticator", "masked_phone": None,
                             "resend_available_in": 0})
        if staff.two_factor_enabled and staff.phone_2fa:
            code = services.issue_otp(staff.phone_2fa, VerificationPurpose.LOGIN)
            notifications.send_sms(staff.phone_2fa, f"Your Ekatostore code is {code}. It expires in 10 minutes.")
            token = services.make_signed_token({"sid": str(staff.id)}, salt="staff-2fa")
            return Response({
                "twofa_required": True, "pre_auth_token": token, "method": "sms",
                "masked_phone": mask_phone(staff.phone_2fa),
                "resend_available_in": int(services.OTP_RESEND_COOLDOWN.total_seconds())})

        raw, expires_at = create_staff_session(staff, request)
        security.record_attempt(request, staff=staff, method="password", result="success")
        return Response({"token": raw, "expires_at": expires_at},
                        status=status.HTTP_200_OK)


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Staff 2FA verify (step 2)",
                       request=serializers.StaffTwoFactorSerializer,
                       responses={200: TokenResponse, 400: ErrorResponse, 429: ErrorResponse}),
)
class StaffTwoFactorView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = serializers.StaffTwoFactorSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = services.read_signed_token(
            ser.validated_data["pre_auth_token"], salt="staff-2fa",
            max_age=settings.TWOFA_PENDING_MINUTES * 60)
        if not payload:
            return Response({"detail": "2FA session expired."},
                            status=status.HTTP_400_BAD_REQUEST)
        staff = StaffUser.objects.filter(id=payload["sid"], is_active=True).first()
        if not staff:
            return Response({"detail": "Invalid session."},
                            status=status.HTTP_400_BAD_REQUEST)

        code = services.normalize_code(ser.validated_data["code"])   # "3717-0672" -> "37170672"
        method = "password_2fa"
        if staff.two_factor_method == "authenticator" and staff.totp_secret:
            ok = security.verify_totp(staff.totp_secret, code)
            if not ok and services.consume_backup_code(staff, code):
                ok, method = True, "backup_code"
            if not ok:
                security.record_attempt(request, staff=staff, method="password_2fa",
                                        result="failed_2fa")
                return api_error("invalid_code", "That code is incorrect.",
                                 status.HTTP_400_BAD_REQUEST)
        else:
            outcome = services.verify_otp(staff.phone_2fa, VerificationPurpose.LOGIN, code)
            if outcome != OTPResult.OK:
                if services.consume_backup_code(staff, code):
                    method = "backup_code"
                else:
                    security.record_attempt(request, staff=staff, method="password_2fa",
                                            result="failed_2fa")
                    return _otp_error(outcome)
        raw, expires_at = create_staff_session(staff, request)
        security.record_attempt(request, staff=staff, method=method, result="success")
        return Response({"token": raw, "expires_at": expires_at})


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Staff logout",
                       request=None,
                       responses={204: None}),
)
class StaffLogoutView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request):
        request.auth_session.revoked_at = timezone.now()
        request.auth_session.save(update_fields=["revoked_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=extend_schema(tags=["Auth · Staff"], summary="List active staff sessions",
                       request=None,
                       responses={200: serializers.SessionSerializer(many=True)}),
)
class StaffSessionsView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def get(self, request):
        active = request.user.sessions.filter(
            revoked_at__isnull=True, expires_at__gt=timezone.now())
        return Response(_session_payload(active, request.auth_session))


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Sign out other staff sessions",
                       request=None,
                       responses={200: RevokeOthersResponse}),
)
class StaffRevokeOthersView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request):
        n = revoke_others(StaffSession, "staff", request.user,
                          request.auth_session.token_hash)
        return Response({"revoked": n})


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Request staff password reset",
                       request=serializers.PasswordResetRequestSerializer,
                       responses={200: DetailResponse}),
)
class StaffPasswordResetRequestView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "reset"

    def post(self, request):
        ser = serializers.PasswordResetRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        email = ser.validated_data["email"].lower()
        staff = StaffUser.objects.filter(email=email, is_active=True).first()
        if staff:  # silent no-op if not found (no user enumeration)
            token = services.make_signed_token({"sid": str(staff.id), "pw": services.password_fingerprint(staff)},
                                               salt="staff-reset")
            link = staff_link(f"/reset?token={token}")
            from apps.common import emails
            from apps.common.mailer import send_branded
            send_branded(email, emails.staff_reset(link, minutes=settings.PASSWORD_RESET_MINUTES),
                         tags={"type": "staff_reset"})
        return Response({"detail": "If the account exists, a reset link was sent."})


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Confirm staff password reset",
                       request=serializers.StaffResetConfirmSerializer,
                       responses={200: DetailResponse, 400: ErrorResponse}),
)
class StaffPasswordResetConfirmView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "reset"

    def post(self, request):
        ser = serializers.StaffResetConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = services.read_signed_token(
            ser.validated_data["token"], salt="staff-reset",
            max_age=settings.PASSWORD_RESET_MINUTES * 60)
        if not payload:
            return Response({"detail": "Reset link invalid or expired."},
                            status=status.HTTP_400_BAD_REQUEST)
        staff = StaffUser.objects.filter(id=payload["sid"], is_active=True).first()
        if payload.get("pw") != services.password_fingerprint(staff):     # already used, or old link
            return Response({"detail": "Reset link invalid or expired."}, status=status.HTTP_400_BAD_REQUEST)
        if not staff:
            return Response({"detail": "Invalid link."}, status=status.HTTP_400_BAD_REQUEST)
        staff.set_password(ser.validated_data["new_password"])
        staff.save(update_fields=["password"])
        # sign out everywhere
        staff.sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        return Response({"detail": "Password updated. Signed out of all devices."})


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Invite a staff member",
                       request=serializers.InviteCreateSerializer,
                       responses={201: DetailResponse}),
)
class StaffInviteCreateView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"

    def post(self, request):
        ser = serializers.InviteCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        role = Role.objects.filter(id=ser.validated_data["role_id"]).first()
        if not role:
            return Response({"detail": "Unknown role."}, status=status.HTTP_400_BAD_REQUEST)
        # Same rule as changing a role: only an Owner can bring someone into a role that
        # moves money (or the Owner role) - else a Manager could invite a second account of
        # their own as Owner and approve their own large refunds.
        from .permissions import can_move_money
        is_owner = request.user.is_superuser or (can_move_money(request.user) and request.user.role_name == "Owner")
        if (role.can_move_money or role.name == "Owner") and not is_owner:
            return Response({"detail": "Only an Owner can invite someone into a role that moves money."},
                            status=status.HTTP_403_FORBIDDEN)
        import secrets
        token = secrets.token_urlsafe(32)
        StaffInvitation.objects.create(
            email=ser.validated_data["email"].lower(), role=role, token=token,
            invited_by=request.user,
            expires_at=timezone.now() + timezone.timedelta(hours=72))
        inv = StaffInvitation.objects.filter(token=token).first()
        link = staff_link(f"/invite/{token}")
        from apps.common import emails
        from apps.common.mailer import send_branded
        send_branded(ser.validated_data["email"], emails.staff_invite(
            request.user.full_name or request.user.email, getattr(role, "name", None), link),
            tags={"type": "staff_invite"})
        from apps.platform.services import record_audit
        record_audit("staff_invited", actor=request.user, target_type="invite",
                     target_id=inv.id, target_ref=inv.email, metadata={"role": role.name})
        return Response({"detail": "Invitation sent.", "id": str(inv.id), "email": inv.email,
                         "role_id": str(role.id), "role_name": role.name,
                         "status": inv.status, "expires_at": inv.expires_at},
                        status=status.HTTP_201_CREATED)


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Accept a staff invite",
                       request=serializers.InviteAcceptSerializer,
                       responses={201: TokenResponse, 400: ErrorResponse}),
)
class StaffInviteAcceptView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        ser = serializers.InviteAcceptSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        inv = StaffInvitation.objects.filter(token=ser.validated_data["token"]).first()
        if not inv or not inv.is_valid():
            return Response({"detail": "Invitation invalid or expired."},
                            status=status.HTTP_400_BAD_REQUEST)
        if StaffUser.objects.filter(email=inv.email).exists():
            return Response({"detail": "Account already exists."},
                            status=status.HTTP_400_BAD_REQUEST)
        staff = StaffUser.objects.create_user(
            email=inv.email, full_name=ser.validated_data["full_name"],
            password=ser.validated_data["password"], role=inv.role,
            phone_2fa=ser.validated_data.get("phone_2fa", ""))
        inv.status = InvitationStatus.ACCEPTED
        inv.accepted_at = timezone.now()
        inv.save(update_fields=["status", "accepted_at", "updated_at"])
        raw, expires_at = create_staff_session(staff, request)
        security.record_attempt(request, staff=staff, method="invite", result="success")
        return Response({"token": raw, "expires_at": expires_at},
                        status=status.HTTP_201_CREATED)


@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Enable staff 2FA (returns backup codes)",
                       request=serializers.TwoFAEnableSerializer,
                       responses={200: BackupCodesResponse}),
)
class StaffTwoFAEnableView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request):
        ser = serializers.TwoFAEnableSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        staff = request.user
        staff.phone_2fa = ser.validated_data["phone_2fa"]
        staff.two_factor_enabled = True
        staff.save(update_fields=["phone_2fa", "two_factor_enabled"])
        codes = services.generate_backup_codes(staff, settings.TWOFA_BACKUP_CODE_COUNT)
        return Response({"backup_codes": codes,
                         "detail": "Store these backup codes now; they won't be shown again."})


# =========================== CUSTOMER ====================================
@extend_schema_view(
    post=extend_schema(tags=["Auth · Customer"], summary="Customer logout",
                       request=None,
                       responses={204: None}),
)
class CustomerLogoutView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request):
        request.auth_session.revoked_at = timezone.now()
        request.auth_session.save(update_fields=["revoked_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=extend_schema(tags=["Auth · Customer"], summary="List active customer sessions",
                       request=None,
                       responses={200: serializers.SessionSerializer(many=True)}),
)
class CustomerSessionsView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        active = request.user.sessions.filter(
            revoked_at__isnull=True, expires_at__gt=timezone.now())
        return Response(_session_payload(active, request.auth_session))


@extend_schema_view(
    get=extend_schema(
        tags=["Auth · Staff"], summary="Current staff (role + permission matrix)",
        responses={200: StaffMeResponse}),
)
class StaffMeView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def get(self, request):
        from .permissions import can_move_money
        staff = request.user
        return Response({
            "id": str(staff.id), "email": staff.email, "full_name": staff.full_name,
            "avatar_url": staff.avatar_url or None,
            "role": staff.role_name, "is_superuser": staff.is_superuser,
            "two_factor_enabled": staff.two_factor_enabled,
            "two_factor_required": bool(getattr(settings, "STAFF_2FA_REQUIRED", True)
                                        and not staff.two_factor_enabled),
            "can_move_money": can_move_money(staff),
            "permissions": staff_permissions(staff),
        })


# =========================== NEW: batch-2 endpoints =======================
@extend_schema_view(
    post=extend_schema(tags=["Auth · Staff"], summary="Resend the staff 2FA code",
                       request=serializers.TwoFAResendSerializer,
                       responses={200: OtpSentResponse, 400: ErrorResponse, 429: ErrorResponse}),
)
class StaffTwoFactorResendView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "otp"

    def post(self, request):
        ser = serializers.TwoFAResendSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = services.read_signed_token(
            ser.validated_data["pre_auth_token"], salt="staff-2fa",
            max_age=settings.TWOFA_PENDING_MINUTES * 60)
        staff = (StaffUser.objects.filter(id=payload["sid"], is_active=True).first()
                 if payload else None)
        if not staff or not staff.phone_2fa:
            return api_error("no_challenge", "2FA session expired. Sign in again.", 400)
        remaining = services.otp_cooldown_remaining(staff.phone_2fa, VerificationPurpose.LOGIN)
        if remaining <= 0:
            code = services.issue_otp(staff.phone_2fa, VerificationPurpose.LOGIN)
            notifications.send_sms(staff.phone_2fa, f"Your Ekatostore code is {code}. It expires in 10 minutes.")
            remaining = int(services.OTP_RESEND_COOLDOWN.total_seconds())
        return Response({"detail": "Code resent.", "resend_available_in": remaining,
                         "masked_phone": mask_phone(staff.phone_2fa)})


@extend_schema_view(
    post=extend_schema(tags=["Auth · Customer"], summary="Sign out other customer sessions",
                       request=None, responses={200: RevokeOthersResponse}),
)
class CustomerRevokeOthersView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request):
        n = revoke_others(CustomerSession, "customer", request.user,
                          request.auth_session.token_hash)
        return Response({"revoked": n})


@extend_schema_view(
    delete=extend_schema(tags=["Auth · Staff"], summary="Revoke one staff session",
                         responses={204: None, 404: ErrorResponse}),
)
class StaffSessionDetailView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def delete(self, request, session_id):
        sess = request.user.sessions.filter(id=session_id, revoked_at__isnull=True).first()
        if not sess:
            return api_error("not_found", "Session not found.", 404)
        sess.revoked_at = timezone.now()
        sess.save(update_fields=["revoked_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    delete=extend_schema(tags=["Auth · Customer"], summary="Revoke one customer session",
                         responses={204: None, 404: ErrorResponse}),
)
class CustomerSessionDetailView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def delete(self, request, session_id):
        sess = request.user.sessions.filter(id=session_id, revoked_at__isnull=True).first()
        if not sess:
            return api_error("not_found", "Session not found.", 404)
        sess.revoked_at = timezone.now()
        sess.save(update_fields=["revoked_at", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=extend_schema(tags=["Auth · Staff"], summary="Preview a staff invite (before accepting)",
                      responses={200: InvitePreviewResponse, 404: ErrorResponse}),
)
class StaffInvitePreviewView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        inv = (StaffInvitation.objects.select_related("role", "invited_by")
               .filter(token=token).first())
        if not inv or not inv.is_valid():
            return api_error("not_found", "Invitation invalid or expired.", 404)
        inviter = None
        if inv.invited_by:
            inviter = {"full_name": inv.invited_by.full_name, "email": inv.invited_by.email}
        return Response({
            "email": inv.email,
            "role": {"id": str(inv.role.id), "name": inv.role.name},
            "invited_by": inviter,
            "expires_at": inv.expires_at, "status": inv.status})


