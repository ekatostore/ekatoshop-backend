"""
Customer sign-in, sign-up and password reset (phone-first).

Every code we send goes through customer_security.send_code (country allowlist,
per-number / per-IP caps, daily SMS ceiling). Password sign-in has a per-account
lockout; a successful code sign-in never is blocked by it and clears it.
"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from apps.notifications.enums import Channel as CommsChannel   # labelled: matches CommsChannelEnum in the API docs
from apps.accounts.enums import Language as LanguageChoice   # labelled: matches LanguageEnum in the API docs
from apps.common.throttles import ScopedRateThrottle
from rest_framework.views import APIView

from apps.common.errors import api_error

from . import customer_security as cs
from . import services
from .auth import CustomerTokenAuthentication, create_customer_session
from .enums import VerificationPurpose
from .models import Customer
from .permissions import IsCustomer
from .services import OTPResult
from .views_auth import _otp_error, mask_phone


# ------------------------------------------------------------------ helpers
def _phone(raw):
    try:
        return services.normalize_phone(raw), None
    except ValidationError:
        return None, api_error("invalid_phone", "Enter a valid phone number.",
                               status.HTTP_400_BAD_REQUEST)


def _refused(exc):
    return api_error(exc.code, exc.detail, exc.status, **exc.extra)


def _signed_in(customer, request, remember=True, **extra):
    cs.clear_failures(customer)
    customer.last_login = timezone.now()
    customer.save(update_fields=["last_login", "updated_at"])
    raw, expires_at = create_customer_session(customer, request, remember=remember)
    from .models import CustomerSession
    from .payout import alert_new_device
    sess = CustomerSession.objects.filter(customer=customer).order_by("-created_at").first()
    if sess:
        alert_new_device(customer, sess)          # "Not you? Lock your account" on a new device
    return Response({"token": raw, "expires_at": expires_at, **extra})


def _password_or_400(password, customer=None, field="password"):
    errs = cs.password_errors(password, customer)
    if errs:
        return Response({field: errs}, status=status.HTTP_400_BAD_REQUEST)
    return None


def _terms_version():
    from apps.platform.services import get_setting
    return get_setting("company", "terms_version", "")


def _client_ip(request):
    from .clientinfo import client_ip
    return client_ip(request)


class _Public(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]


# ------------------------------------------------------------------ serializers
class _Phone(serializers.Serializer):
    phone = serializers.CharField(max_length=20)


class _PhoneOrEmail(serializers.Serializer):
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs.get("phone") and not attrs.get("email"):
            raise serializers.ValidationError({"phone": ["Give a phone or an email."]})
        return attrs


class _Verify(_PhoneOrEmail):
    code = serializers.CharField(max_length=8)
    remember = serializers.BooleanField(required=False, help_text="Default true (30-day session).")


class _Signup(serializers.Serializer):
    full_name = serializers.CharField(max_length=120)
    phone = serializers.CharField(max_length=20)
    momo_payout_number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    password = serializers.CharField(required=False, allow_blank=True, write_only=True)
    preferred_channel = serializers.ChoiceField(choices=CommsChannel.choices,
                                                default="sms")
    language = serializers.ChoiceField(choices=LanguageChoice.choices, default="en")
    referral_code = serializers.CharField(required=False, allow_blank=True, default="")
    accepted_terms = serializers.BooleanField()
    marketing_whatsapp_opt_in = serializers.BooleanField(required=False, default=False)

    def validate_accepted_terms(self, v):
        if v is not True:
            raise serializers.ValidationError("You need to accept the terms and refund policy.")
        return v


class _Login(serializers.Serializer):
    identifier = serializers.CharField(help_text="phone or email")
    password = serializers.CharField(write_only=True)
    remember = serializers.BooleanField(required=False, help_text="Default true (30-day session).")


class _ResetRequest(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    channel = serializers.ChoiceField(choices=["sms", "email"], default="sms")


class _ResetVerify(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    code = serializers.CharField(max_length=8)


class _ResetConfirm(serializers.Serializer):
    reset_token = serializers.CharField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    code = serializers.CharField(max_length=8, required=False, allow_blank=True)
    new_password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        if not attrs.get("reset_token") and not (attrs.get("phone") and attrs.get("code")):
            raise serializers.ValidationError(
                {"reset_token": ["Send reset_token (or phone + code)."]})
        return attrs


# ------------------------------------------------------------------ start / signup / verify
class _StartOut(serializers.Serializer):
    action = serializers.ChoiceField(choices=["login", "verify", "signup"])
    resend_available_in = serializers.IntegerField()        # always sent (0 for signup)
    masked_phone = serializers.CharField(required=False, allow_null=True)
    expires_in = serializers.IntegerField(required=False)
    has_password = serializers.BooleanField(required=False)


class _CodeSentOut(serializers.Serializer):
    detail = serializers.CharField(required=False)
    customer_id = serializers.UUIDField(required=False)
    resend_available_in = serializers.IntegerField(required=False)
    expires_in = serializers.IntegerField(required=False)
    masked_phone = serializers.CharField(required=False, allow_null=True)


class _TokenOut(serializers.Serializer):
    token = serializers.CharField()
    expires_at = serializers.DateTimeField()                # always sent


class CustomerStartView(_Public):
    """Phone-first entry: login (code sent) · verify (signup code resent) · signup."""
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Phone entry: login, verify or signup",
                   request=_Phone, responses=_StartOut)
    def post(self, request):
        ser = _Phone(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        customer = Customer.objects.filter(phone=phone).first()
        if not customer or customer.is_suspended:
            if not cs.can_receive_codes(phone):
                return api_error("unsupported_country",
                                 "We can't send codes to numbers in this country yet.", 400)
            return Response({"action": "signup", "resend_available_in": 0,
                             "masked_phone": None, "expires_in": cs.EXPIRES_IN,
                             # sign-up will need an email for countries we can't text
                             "email_required": cs.email_route(phone)})
        purpose = (VerificationPurpose.LOGIN if customer.phone_verified
                   else VerificationPurpose.SIGNUP)
        remaining = services.otp_cooldown_remaining(phone, purpose)
        if remaining <= 0:
            try:
                remaining = cs.send_code(phone, purpose, request)
            except cs.SendRefused as exc:
                return _refused(exc)
        dest = cs.code_destination(phone)
        return Response({"action": "login" if customer.phone_verified else "verify",
                         "resend_available_in": remaining,
                         "masked_phone": dest["sent_to"] or mask_phone(phone), **dest,
                         "expires_in": cs.EXPIRES_IN,
                         "has_password": bool(customer.password)})


class CustomerSignupView(_Public):
    throttle_scope = "signup"

    @extend_schema(tags=["Auth · Customer"], summary="Create account (terms required)",
                   request=_Signup, responses={201: _CodeSentOut, 200: _CodeSentOut})
    def post(self, request):
        ser = _Signup(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        phone, err = _phone(d["phone"])
        if err:
            return err
        existing = Customer.objects.filter(phone=phone).first()
        if existing and existing.phone_verified:
            return api_error("phone_exists", "An account with this phone already exists.",
                             status.HTTP_409_CONFLICT)
        email = (d.get("email") or "").strip().lower()
        if cs.email_route(phone) and not email:
            return api_error("email_required", "Enter your email address - we can't text numbers in this "
                             "country yet, so we'll email your code.", 400, field="email")
        if email and Customer.objects.filter(email__iexact=email).exclude(
                id=getattr(existing, "id", None)).exists():
            return api_error("email_exists", "Another account uses this email.",
                             status.HTTP_409_CONFLICT)
        if d.get("password"):
            bad = _password_or_400(d["password"])
            if bad:
                return bad
        now = timezone.now()
        consent = {"terms_version": _terms_version(), "terms_accepted_at": now,
                   "terms_accepted_ip": _client_ip(request),
                   "marketing_whatsapp_opt_in": d["marketing_whatsapp_opt_in"],
                   "marketing_opt_in_at": now if d["marketing_whatsapp_opt_in"] else None}
        if existing:           # unverified: refresh consent, resend the code
            for k, v in consent.items():
                setattr(existing, k, v)
            existing.save(update_fields=[*consent, "updated_at"])
            remaining = services.otp_cooldown_remaining(phone, VerificationPurpose.SIGNUP)
            if remaining <= 0:
                try:
                    remaining = cs.send_code(phone, VerificationPurpose.SIGNUP, request)
                except cs.SendRefused as exc:
                    return _refused(exc)
            dest = cs.code_destination(phone, email)
            return Response({"detail": "Verify the code we sent you.",
                             "customer_id": str(existing.id), "resend_available_in": remaining,
                             "expires_in": cs.EXPIRES_IN, **dest}, status=status.HTTP_200_OK)
        by_email = cs.email_route(phone)       # a country we can't text: the code goes by email
        try:
            cs.guard(phone, _client_ip(request), channel="email" if by_email else "sms", request=request)
        except cs.SendRefused as exc:
            return _refused(exc)
        # MoMo is Ghana-only: a foreign number is never a payout number by default.
        momo = d.get("momo_payout_number") or (phone if cs.region_of(phone) == "GH" else "")
        try:
            with transaction.atomic():
                customer = Customer.objects.create_customer(
                    phone=phone, full_name=d["full_name"], password=d.get("password") or None,
                    momo_payout_number=momo, email=email,
                    preferred_channel=d["preferred_channel"], language=d["language"])
                for k, v in consent.items():
                    setattr(customer, k, v)
                customer.save(update_fields=[*consent, "updated_at"])
        except (ValidationError, IntegrityError):
            return Response({"detail": "Could not create the account."},
                            status=status.HTTP_400_BAD_REQUEST)
        if d.get("referral_code"):
            from apps.engagement.services import record_referral
            record_referral(d["referral_code"], customer)
        if email and not cs.email_route(phone):   # emailed code below verifies it otherwise
            cs.send_email_verification(customer)
        try:
            cooldown = cs.send_code(phone, VerificationPurpose.SIGNUP, request, email=email or None)
        except cs.SendRefused as exc:
            return _refused(exc)
        return Response({"detail": "Verify the code we sent you.",
                         "customer_id": str(customer.id), "resend_available_in": cooldown,
                         "expires_in": cs.EXPIRES_IN, **cs.code_destination(phone, email)},
                        status=status.HTTP_201_CREATED)


class CustomerVerifyPhoneView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Verify the signup code (signs in)",
                   request=_Verify, responses=_TokenOut)
    def post(self, request):
        ser = _Verify(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data.get("phone") or "")
        if err:
            return err
        customer = Customer.objects.filter(phone=phone).first()
        if not customer:
            return api_error("not_found", "No account for this phone.", 400)
        outcome = services.verify_otp(phone, VerificationPurpose.SIGNUP,
                                      ser.validated_data["code"])
        if outcome != OTPResult.OK:
            return _otp_error(outcome)
        customer.phone_verified = True
        fields = ["phone_verified", "updated_at"]
        if cs.email_route(phone) and customer.email:     # the code went to their email
            customer.email_verified, customer.email_verified_at = True, timezone.now()
            customer.verified_via = "email"
            fields += ["email_verified", "email_verified_at", "verified_via"]
        customer.save(update_fields=fields)
        return _signed_in(customer, request, ser.validated_data.get("remember", True))


class CustomerVerifyResendView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Resend the signup code", request=_Phone, responses=_CodeSentOut)
    def post(self, request):
        ser = _Phone(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        cooldown = int(services.OTP_RESEND_COOLDOWN.total_seconds())
        if Customer.objects.filter(phone=phone, phone_verified=False).exists():
            remaining = services.otp_cooldown_remaining(phone, VerificationPurpose.SIGNUP)
            if remaining > 0:
                return api_error("otp_cooldown", "Please wait before requesting another code.",
                                 429, resend_available_in=remaining)
            try:
                cooldown = cs.send_code(phone, VerificationPurpose.SIGNUP, request)
            except cs.SendRefused as exc:
                return _refused(exc)
        return Response({"detail": "If the account is pending verification, a code was sent.",
                         "resend_available_in": cooldown, "expires_in": cs.EXPIRES_IN})


# ------------------------------------------------------------------ sign-in
class CustomerPasswordLoginView(_Public):
    throttle_scope = "login"

    @extend_schema(tags=["Auth · Customer"], summary="Password sign-in (per-account lockout)",
                   request=_Login, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _Login(data=request.data)
        ser.is_valid(raise_exception=True)
        ident = ser.validated_data["identifier"].strip()
        try:
            customer = Customer.objects.filter(phone=services.normalize_phone(ident)).first()
        except ValidationError:
            customer = Customer.objects.filter(email__iexact=ident).first()
        if customer and (wait := cs.locked_for(customer)):
            return api_error("account_locked",
                             "Too many wrong passwords. Try again later, or sign in with a "
                             "code.", 429, retry_after=wait, locked_until=customer.locked_until)
        if (not customer or customer.is_suspended
                or not customer.check_password(ser.validated_data["password"])):
            if customer and not customer.is_suspended:
                left = cs.register_failure(customer)
                if left == 0:
                    return api_error("account_locked",
                                     "Too many wrong passwords. Try again later, or sign in "
                                     "with a code.", 429,
                                     retry_after=int(cs.LOCKOUT.total_seconds()),
                                     locked_until=customer.locked_until)
                return api_error("invalid_credentials", "That password doesn't match.", 400,
                                 attempts_remaining=left)
            return api_error("invalid_credentials", "Invalid phone/email or password.", 400)
        return _signed_in(customer, request, ser.validated_data.get("remember", True))


def _customer_for(data):
    """phone or verified email -> (customer, phone) or (None, error Response)."""
    if data.get("phone"):
        phone, err = _phone(data["phone"])
        if err:
            return None, err
        return Customer.objects.filter(phone=phone, is_suspended=False).first(), phone
    c = Customer.objects.filter(email__iexact=data["email"], email_verified=True,
                                is_suspended=False).first()
    return c, (c.phone if c else None)


class CustomerOtpRequestView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Send a sign-in code (SMS, or email "
                   "for a verified email)", request=_PhoneOrEmail, responses=_CodeSentOut)
    def post(self, request):
        ser = _PhoneOrEmail(data=request.data)
        ser.is_valid(raise_exception=True)
        by_email = bool(ser.validated_data.get("email")) and not ser.validated_data.get("phone")
        customer, phone = _customer_for(ser.validated_data)
        if customer is None and hasattr(phone, "status_code"):
            return phone
        resend = int(services.OTP_RESEND_COOLDOWN.total_seconds())
        if customer:                     # silent if unknown (no enumeration)
            remaining = services.otp_cooldown_remaining(customer.phone, VerificationPurpose.LOGIN)
            if remaining > 0:
                resend = remaining
            else:
                try:
                    resend = cs.send_code(customer.phone, VerificationPurpose.LOGIN, request,
                                          channel="email" if by_email else "sms",
                                          email=customer.email)
                except cs.SendRefused as exc:
                    return _refused(exc)
        return Response({"detail": "If the account exists, a code was sent.",
                         "resend_available_in": resend, "expires_in": cs.EXPIRES_IN})


class CustomerOtpVerifyView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Verify a sign-in code", request=_Verify, responses=_TokenOut)
    def post(self, request):
        ser = _Verify(data=request.data)
        ser.is_valid(raise_exception=True)
        customer, phone = _customer_for(ser.validated_data)
        if customer is None and hasattr(phone, "status_code"):
            return phone
        if not customer:
            return api_error("not_found", "No account for this phone or email.", 400)
        outcome = services.verify_otp(customer.phone, VerificationPurpose.LOGIN,
                                      ser.validated_data["code"])
        if outcome != OTPResult.OK:
            return _otp_error(outcome)
        if not customer.phone_verified and ser.validated_data.get("phone"):
            customer.phone_verified = True
            customer.save(update_fields=["phone_verified", "updated_at"])
        return _signed_in(customer, request, ser.validated_data.get("remember", True))


# ------------------------------------------------------------------ password reset
class CustomerResetOptionsView(_Public):
    """What the reset screen can offer before sending anything (C9)."""
    throttle_scope = "reset"

    @extend_schema(tags=["Auth · Customer"], summary="Reset options for a phone", request=_Phone, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _Phone(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        c = Customer.objects.filter(phone=phone, is_suspended=False).first()
        return Response({"sms": mask_phone(phone),
                         "email": cs.mask_email(c.email) if c and c.email_verified else None})


class CustomerPasswordResetRequestView(_Public):
    throttle_scope = "reset"

    @extend_schema(tags=["Auth · Customer"], summary="Send a reset code (SMS or verified email)",
                   request=_ResetRequest, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _ResetRequest(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        channel = ser.validated_data["channel"]
        resend = int(services.OTP_RESEND_COOLDOWN.total_seconds())
        masked_email = None
        c = Customer.objects.filter(phone=phone, is_suspended=False).first()
        if c and channel == "email" and not (c.email and c.email_verified):
            return api_error("email_unavailable", "This account has no verified email. Use SMS.",
                             400)
        if c:
            masked_email = cs.mask_email(c.email) if channel == "email" else None
            remaining = services.otp_cooldown_remaining(phone, VerificationPurpose.RESET)
            if remaining > 0:
                resend = remaining
            else:
                try:
                    resend = cs.send_code(phone, VerificationPurpose.RESET, request,
                                          channel=channel, email=c.email)
                except cs.SendRefused as exc:
                    return _refused(exc)
        return Response({"detail": "If the number is registered, a reset code was sent.",
                         "resend_available_in": resend, "expires_in": cs.EXPIRES_IN,
                         "channel": channel, "masked_email": masked_email})


class CustomerPasswordResetVerifyView(_Public):
    """Check the code on its own step (C1) -> single-use reset_token (10 min)."""
    throttle_scope = "reset"

    @extend_schema(tags=["Auth · Customer"], summary="Verify a reset code", request=_ResetVerify, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _ResetVerify(data=request.data)
        ser.is_valid(raise_exception=True)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        customer = Customer.objects.filter(phone=phone).first()
        if not customer:
            return api_error("not_found", "No account for this phone.", 400)
        outcome = services.verify_otp(phone, VerificationPurpose.RESET, ser.validated_data["code"])
        if outcome != OTPResult.OK:
            return _otp_error(outcome)
        return Response({"reset_token": cs.issue_reset_token(customer),
                         "expires_in": cs.EXPIRES_IN})


class CustomerPasswordResetConfirmView(_Public):
    throttle_scope = "reset"

    @extend_schema(tags=["Auth · Customer"], summary="Set the new password (signs in)",
                   request=_ResetConfirm, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from .clientinfo import describe_device
        ser = _ResetConfirm(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if d.get("reset_token"):
            data = services.read_signed_token(d["reset_token"], salt=cs.RESET_SALT,
                                              max_age=cs.EXPIRES_IN)
            customer = (Customer.objects.filter(id=data.get("cid")).first() if data else None)
            if not customer or not customer.reset_nonce or data.get("n") != customer.reset_nonce:
                return api_error("reset_token_invalid",
                                 "This reset link has expired. Ask for a new code.", 400)
        else:
            phone, err = _phone(d["phone"])
            if err:
                return err
            customer = Customer.objects.filter(phone=phone).first()
            if not customer:
                return api_error("not_found", "No account for this phone.", 400)
            outcome = services.verify_otp(phone, VerificationPurpose.RESET, d["code"])
            if outcome != OTPResult.OK:
                return _otp_error(outcome)
        bad = _password_or_400(d["new_password"], customer, field="new_password")
        if bad:
            return bad
        now = timezone.now()
        active = list(customer.sessions.filter(revoked_at__isnull=True, expires_at__gt=now))
        customer.set_password(d["new_password"])
        customer.reset_nonce = ""
        customer.save(update_fields=["password", "reset_nonce", "updated_at"])
        customer.sessions.filter(revoked_at__isnull=True).update(revoked_at=now)
        revoked = [{"device": describe_device(s.user_agent)["label"], "location": s.location or None,
                    "last_active_at": s.last_active_at} for s in active]
        return _signed_in(customer, request, True, sessions_revoked=len(active),
                          changed_at=now, revoked_sessions=revoked)


# ------------------------------------------------------------------ profile & email
class _MePatch(serializers.Serializer):
    full_name = serializers.CharField(max_length=120, required=False)
    email = serializers.EmailField(required=False, allow_blank=True)
    preferred_channel = serializers.ChoiceField(choices=CommsChannel.choices,
                                                required=False)
    language = serializers.ChoiceField(choices=LanguageChoice.choices, required=False)
    marketing_whatsapp_opt_in = serializers.BooleanField(required=False)
    avatar_url = serializers.CharField(required=False, allow_blank=True, max_length=500,
                                       help_text="From shop/uploads/sign {purpose: avatars}; '' removes it.")


def me_payload(c):
    return {"id": str(c.id), "full_name": c.full_name, "phone": c.phone,
            "email": c.email or "", "email_verified": c.email_verified,
            "phone_verified": c.phone_verified, "wallet_balance": str(c.wallet_balance),
            "referral_code": c.referral_code, "preferred_channel": c.preferred_channel,
            "language": c.language, "has_password": bool(c.password),
            "google_linked": bool(c.google_sub),
            "marketing_whatsapp_opt_in": c.marketing_whatsapp_opt_in,
            "terms_version": c.terms_version or None, "avatar_url": c.avatar_url or None}


class CustomerMeView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Auth · Customer"], summary="My profile", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(me_payload(request.user))

    @extend_schema(tags=["Auth · Customer"], summary="Update my profile / marketing consent",
                   request=_MePatch, responses=OpenApiTypes.OBJECT)
    def patch(self, request):
        ser = _MePatch(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        d, c = ser.validated_data, request.user
        fields = []
        for k in ("full_name", "preferred_channel", "language"):
            if k in d:
                setattr(c, k, d[k])
                fields.append(k)
        if "avatar_url" in d:
            from .avatars import clean_avatar_url
            c.avatar_url = clean_avatar_url(d["avatar_url"], kind="customers", person_id=c.id)
            fields.append("avatar_url")
        if "marketing_whatsapp_opt_in" in d and d["marketing_whatsapp_opt_in"] != \
                c.marketing_whatsapp_opt_in:
            c.marketing_whatsapp_opt_in = d["marketing_whatsapp_opt_in"]
            c.marketing_opt_in_at = timezone.now()
            fields += ["marketing_whatsapp_opt_in", "marketing_opt_in_at"]
        new_email = (d.get("email") or "").strip().lower() if "email" in d else None
        if new_email is not None and new_email != (c.email or "").lower():
            if new_email and Customer.objects.filter(email__iexact=new_email).exclude(
                    id=c.id).exists():
                return api_error("email_exists", "Another account uses this email.", 409)
            c.email, c.email_verified, c.email_verified_at = new_email, False, None
            fields += ["email", "email_verified", "email_verified_at"]
        if fields:
            c.save(update_fields=[*fields, "updated_at"])
        if new_email:
            cs.send_email_verification(c)
        return Response(me_payload(c))


class CustomerEmailVerifyView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Confirm an email (link token)", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        data = services.read_signed_token(str(request.data.get("token", "")),
                                          salt=cs.EMAIL_VERIFY_SALT, max_age=48 * 3600)
        c = Customer.objects.filter(id=(data or {}).get("cid")).first() if data else None
        if not c or (c.email or "").lower() != data.get("email"):
            return api_error("token_invalid", "This link is invalid or has expired.", 400)
        c.email_verified, c.email_verified_at = True, timezone.now()
        c.save(update_fields=["email_verified", "email_verified_at", "updated_at"])
        return Response({"detail": "Email confirmed.", "email": c.email})


class CustomerEmailSendVerificationView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "reset"

    @extend_schema(tags=["Auth · Customer"], summary="Resend my email confirmation link",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        c = request.user
        if not c.email:
            return api_error("no_email", "Add an email first.", 400)
        if c.email_verified:
            return Response({"detail": "Already confirmed."})
        cs.send_email_verification(c)
        return Response({"detail": "Confirmation link sent."})


class PasswordPolicyView(_Public):
    throttle_scope = None
    throttle_classes = []

    @extend_schema(tags=["Auth · Customer"], summary="Customer password rules", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(cs.POLICY)


# ------------------------------------------------------------------ Google
class _GoogleIn(serializers.Serializer):
    id_token = serializers.CharField()
    remember = serializers.BooleanField(required=False, help_text="Default true (30-day session).")


class _GoogleSend(serializers.Serializer):
    google_ticket = serializers.CharField()
    phone = serializers.CharField(max_length=20)


class _GoogleComplete(_GoogleSend):
    code = serializers.CharField(max_length=8)
    accepted_terms = serializers.BooleanField(required=False, default=False)
    marketing_whatsapp_opt_in = serializers.BooleanField(required=False, default=False)
    remember = serializers.BooleanField(required=False, help_text="Default true (30-day session).")


def _ticket(raw):
    return services.read_signed_token(raw, salt=cs.GOOGLE_SALT, max_age=15 * 60)


class GoogleSignInView(_Public):
    """Signs in a linked account; otherwise returns needs_phone + a 15-minute
    google_ticket. Never links on a matching email."""
    throttle_scope = "login"

    @extend_schema(tags=["Auth · Customer"], summary="Continue with Google", request=_GoogleIn, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _GoogleIn(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            info = cs.verify_google_id_token(ser.validated_data["id_token"])
        except Exception as exc:  # noqa: BLE001 - invalid / expired / wrong audience
            return api_error("google_token_invalid", str(exc) or "Invalid Google token.", 400)
        linked = Customer.objects.filter(google_sub=info["sub"], is_suspended=False).first()
        if linked:
            return _signed_in(linked, request, ser.validated_data.get("remember", True))
        ticket = services.make_signed_token(info, salt=cs.GOOGLE_SALT)
        return Response({"status": "needs_phone", "google_ticket": ticket,
                         "full_name": info["name"], "email": info["email"]})


class GoogleSendCodeView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Google: send a code to the phone",
                   request=_GoogleSend, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _GoogleSend(data=request.data)
        ser.is_valid(raise_exception=True)
        if not _ticket(ser.validated_data["google_ticket"]):
            return api_error("google_ticket_invalid", "Start again with Google.", 400)
        phone, err = _phone(ser.validated_data["phone"])
        if err:
            return err
        google_email = (_ticket(ser.validated_data["google_ticket"]) or {}).get("email") or ""
        email = cs._customer_email(phone) or google_email      # countries we can't text: by email
        remaining = services.otp_cooldown_remaining(phone, VerificationPurpose.LOGIN)
        if remaining <= 0:
            try:
                remaining = cs.send_code(phone, VerificationPurpose.LOGIN, request, email=email or None)
            except cs.SendRefused as exc:
                return _refused(exc)
        exists = Customer.objects.filter(phone=phone).exists()
        dest = cs.code_destination(phone, email)
        return Response({"resend_available_in": remaining, "expires_in": cs.EXPIRES_IN,
                         "masked_phone": dest["sent_to"] or mask_phone(phone), **dest,
                         "account": "existing" if exists else "new"})


class GoogleCompleteView(_Public):
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Google: verify the phone and link / create",
                   request=_GoogleComplete, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        ser = _GoogleComplete(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        info = _ticket(d["google_ticket"])
        if not info:
            return api_error("google_ticket_invalid", "Start again with Google.", 400)
        phone, err = _phone(d["phone"])
        if err:
            return err
        outcome = services.verify_otp(phone, VerificationPurpose.LOGIN, d["code"])
        if outcome != OTPResult.OK:
            return _otp_error(outcome)
        if Customer.objects.filter(google_sub=info["sub"]).exclude(phone=phone).exists():
            return api_error("google_linked_elsewhere",
                             "This Google account is linked to another number.", 409)
        customer = Customer.objects.filter(phone=phone).first()
        if customer:
            if customer.is_suspended:
                return api_error("account_inactive", "Account is not active.", 400)
            if customer.google_sub and customer.google_sub != info["sub"]:
                return api_error("google_conflict",
                                 "This number is linked to a different Google account.", 409)
            customer.google_sub = info["sub"]
            customer.phone_verified = True
            customer.save(update_fields=["google_sub", "phone_verified", "updated_at"])
            return _signed_in(customer, request, d.get("remember", True), created=False)
        if not d["accepted_terms"]:
            return Response({"accepted_terms": ["You need to accept the terms and refund policy."]},
                            status=400)
        email = info["email"]
        email_free = email and not Customer.objects.filter(email__iexact=email).exists()
        now = timezone.now()
        with transaction.atomic():
            customer = Customer.objects.create_customer(
                phone=phone, full_name=info["name"] or phone, password=None,
                momo_payout_number=phone, email=email if email_free else "",
                preferred_channel="sms", language="en")
            customer.google_sub = info["sub"]
            customer.phone_verified = True
            customer.email_verified = bool(email_free)          # Google verified it
            customer.email_verified_at = now if email_free else None
            customer.terms_version = _terms_version()
            customer.terms_accepted_at = now
            customer.terms_accepted_ip = _client_ip(request)
            customer.marketing_whatsapp_opt_in = d["marketing_whatsapp_opt_in"]
            customer.marketing_opt_in_at = now if d["marketing_whatsapp_opt_in"] else None
            customer.save()
        return _signed_in(customer, request, d.get("remember", True), created=True)



class ChangePhoneView(APIView):
    """POST auth/customer/change-phone/ {phone} -> code to the NEW number."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Start changing my phone number", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        phone, err = _phone(str((request.data or {}).get("phone", "")))
        if err:
            return err
        c = request.user
        if phone == c.phone:
            return api_error("same_phone", "That's already your number.", 400)
        if Customer.objects.filter(phone=phone).exclude(id=c.id).exists():
            return api_error("phone_exists", "Another account uses this number.", 409)
        c.pending_phone = phone
        c.save(update_fields=["pending_phone", "updated_at"])
        try:
            cooldown = cs.send_code(phone, VerificationPurpose.LOGIN, request,
                                    email=request.user.email or None)   # if we can't text that country
        except cs.SendRefused as exc:
            return _refused(exc)
        return Response({"masked_phone": mask_phone(phone), "resend_available_in": cooldown,
                         "expires_in": cs.EXPIRES_IN})


class ChangePhoneVerifyView(APIView):
    """POST auth/customer/change-phone/verify/ {code} -> switch, sign out others."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "otp"

    @extend_schema(tags=["Auth · Customer"], summary="Confirm my new phone number", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        c = request.user
        if not c.pending_phone:
            return api_error("no_challenge", "Start the change first.", 400)
        outcome = services.verify_otp(c.pending_phone, VerificationPurpose.LOGIN,
                                      str((request.data or {}).get("code", "")))
        if outcome != OTPResult.OK:
            return _otp_error(outcome)
        if Customer.objects.filter(phone=c.pending_phone).exclude(id=c.id).exists():
            return api_error("phone_exists", "Another account uses this number.", 409)
        old = c.phone
        c.phone, c.pending_phone, c.phone_verified = c.pending_phone, "", True
        c.paystack_recipient_code = ""         # payouts follow the new number
        c.save(update_fields=["phone", "pending_phone", "phone_verified",
                              "paystack_recipient_code", "updated_at"])
        current = getattr(request, "auth_session", None)
        others = c.sessions.filter(revoked_at__isnull=True)
        if current is not None:
            others = others.exclude(id=current.id)
        revoked = others.update(revoked_at=timezone.now())
        from apps.platform.services import record_audit
        record_audit("customer_phone_changed", actor=None, target_type="customer",
                     target_id=c.id, target_ref=c.phone,
                     metadata={"old": mask_phone(old), "sessions_revoked": revoked})
        return Response({"phone": c.phone, "sessions_revoked": revoked})
