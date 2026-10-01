"""Reusable response serializers for OpenAPI documentation (drf-spectacular)."""
from rest_framework import serializers


class DetailResponse(serializers.Serializer):
    detail = serializers.CharField()


class TokenResponse(serializers.Serializer):
    token = serializers.CharField(help_text="Opaque session bearer token.")
    expires_at = serializers.DateTimeField(
        required=False,
        help_text="When this token expires if idle. Slides on activity; size the "
                  "\"keep me signed in\" cookie to this, not a fixed 30 days.")


class StaffLoginResponse(serializers.Serializer):
    token = serializers.CharField(required=False, help_text="Set when 2FA is not required.")
    twofa_required = serializers.BooleanField(required=False)
    pre_auth_token = serializers.CharField(required=False,
                                           help_text="Pass to /staff/login/2fa/ with the code.")
    masked_phone = serializers.CharField(
        required=False, help_text="Masked 2FA number, e.g. \"024 •• •• 412\".")
    expires_at = serializers.DateTimeField(
        required=False, help_text="Token idle-expiry (set when no 2FA is required).")
    resend_available_in = serializers.IntegerField(
        required=False, help_text="On the 2FA branch: seconds before \"Resend\" is allowed.")


class BackupCodesResponse(serializers.Serializer):
    backup_codes = serializers.ListField(child=serializers.CharField())
    detail = serializers.CharField()


class SignupResponse(serializers.Serializer):
    detail = serializers.CharField()
    customer_id = serializers.UUIDField()
    resend_available_in = serializers.IntegerField(required=False)


class WalletTxnLine(serializers.Serializer):
    posted_at = serializers.DateTimeField()
    description = serializers.CharField()
    debit = serializers.DecimalField(max_digits=14, decimal_places=2)
    credit = serializers.DecimalField(max_digits=14, decimal_places=2)


class WalletResponse(serializers.Serializer):
    balance = serializers.CharField()
    transactions = WalletTxnLine(many=True)


class RefundBatchRunResponse(serializers.Serializer):
    batch_id = serializers.CharField()
    count = serializers.IntegerField()
    total_amount = serializers.CharField()


class FailRefundResponse(serializers.Serializer):
    detail = serializers.CharField()
    refunds = serializers.IntegerField()


class FeePostResponse(serializers.Serializer):
    detail = serializers.CharField()
    posted = serializers.IntegerField()
    total = serializers.CharField()


class CancelOrderResponse(serializers.Serializer):
    detail = serializers.CharField()
    refund_code = serializers.CharField()


class SupplierPaymentResponse(serializers.Serializer):
    detail = serializers.CharField()
    payment_id = serializers.CharField()
    po_stage = serializers.CharField()


class ReceiveLineResponse(serializers.Serializer):
    id = serializers.CharField()
    units = serializers.IntegerField()
    units_received = serializers.IntegerField()
    discrepancy_note = serializers.CharField()


class LastMileResponse(serializers.Serializer):
    id = serializers.CharField()
    courier = serializers.CharField()


class PayoutLinkResponse(serializers.Serializer):
    detail = serializers.CharField()
    expires_at = serializers.DateTimeField()


class DrainResponse(serializers.Serializer):
    processed = serializers.IntegerField()
    dispatched = serializers.IntegerField(help_text="Directly-queued sends delivered.")


class ReferralOverviewResponse(serializers.Serializer):
    referral_code = serializers.CharField()
    credit_earned = serializers.CharField()
    referrals = serializers.ListField(child=serializers.DictField())


class ErrorResponse(serializers.Serializer):
    code = serializers.CharField(help_text="Stable machine-readable error code.")
    detail = serializers.CharField(help_text="Human-readable message.")
    attempts_remaining = serializers.IntegerField(required=False)
    retry_after = serializers.IntegerField(required=False, help_text="Seconds until unlock.")
    resend_available_in = serializers.IntegerField(
        required=False, help_text="Seconds until resend.")
    locked_until = serializers.DateTimeField(
        required=False, help_text="Set on account_locked: when the lock lifts.")


class OtpSentResponse(serializers.Serializer):
    detail = serializers.CharField()
    resend_available_in = serializers.IntegerField(
        help_text="Seconds until another code can be sent.")
    customer_id = serializers.UUIDField(required=False)
    masked_phone = serializers.CharField(required=False)


class StaffMeResponse(serializers.Serializer):
    id = serializers.UUIDField()
    email = serializers.EmailField()
    full_name = serializers.CharField()
    role = serializers.CharField(allow_null=True)
    is_superuser = serializers.BooleanField()
    two_factor_enabled = serializers.BooleanField()
    can_move_money = serializers.BooleanField()
    permissions = serializers.DictField(
        child=serializers.DictField(child=serializers.BooleanField()),
        help_text="area -> {view, create, edit, approve}")


class CustomerMeResponse(serializers.Serializer):
    id = serializers.UUIDField()
    full_name = serializers.CharField()
    phone = serializers.CharField()
    email = serializers.EmailField(allow_blank=True)
    phone_verified = serializers.BooleanField()
    wallet_balance = serializers.DecimalField(max_digits=14, decimal_places=2)
    referral_code = serializers.CharField()
    preferred_channel = serializers.CharField()
    language = serializers.CharField()


# --- Typed responses for previously free-form endpoints -------------------
class CheckoutOrderPart(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    status = serializers.CharField()
    quantity = serializers.IntegerField()
    total_amount = serializers.DecimalField(max_digits=14, decimal_places=2)
    wallet_applied = serializers.DecimalField(max_digits=14, decimal_places=2)


class CheckoutPaymentPart(serializers.Serializer):
    reference = serializers.CharField(allow_null=True,
                                      help_text="Paystack transaction reference.")
    access_code = serializers.CharField(allow_null=True,
                                        help_text="Paystack access code for inline/checkout.")
    authorization_url = serializers.CharField(
        allow_null=True,
        help_text="Redirect the buyer here to pay. Null when the order is fully "
                  "covered by wallet (no payment required).")
    status = serializers.CharField(help_text="pending | succeeded (wallet-covered).")


class CheckoutResponse(serializers.Serializer):
    order = CheckoutOrderPart()
    payment = CheckoutPaymentPart()


class TrackingEvent(serializers.Serializer):
    to_stage = serializers.CharField()
    stage_date = serializers.DateField(allow_null=True)
    new_eta = serializers.DateField(allow_null=True)


class OrderTrackingResponse(serializers.Serializer):
    shipment_code = serializers.CharField(required=False, allow_null=True)
    mode = serializers.CharField(required=False)
    route = serializers.CharField(required=False)
    stage = serializers.CharField(allow_null=True)
    eta = serializers.DateField(required=False, allow_null=True)
    exception = serializers.BooleanField(required=False)
    events = TrackingEvent(many=True)
    detail = serializers.CharField(required=False, help_text="Set when not yet shipped.")


class RecordPaymentResponse(serializers.Serializer):
    detail = serializers.CharField()
    payment_id = serializers.UUIDField()
    status = serializers.CharField()


class FinancialSummaryResponse(serializers.Serializer):
    cash_paystack = serializers.DecimalField(max_digits=16, decimal_places=2)
    cash_holding = serializers.DecimalField(max_digits=16, decimal_places=2)
    escrow_held = serializers.DecimalField(max_digits=16, decimal_places=2)
    refund_liability = serializers.DecimalField(max_digits=16, decimal_places=2)
    wallet_liability = serializers.DecimalField(max_digits=16, decimal_places=2)
    sales_revenue = serializers.DecimalField(max_digits=16, decimal_places=2)
    processing_fees = serializers.DecimalField(max_digits=16, decimal_places=2)
    float_cover_ratio = serializers.DecimalField(max_digits=8, decimal_places=4, allow_null=True)
    float_ok = serializers.BooleanField()


class CampaignFunnelResponse(serializers.Serializer):
    by_status = serializers.DictField(child=serializers.IntegerField())
    success_rate = serializers.FloatField(allow_null=True)


class OperationsSummaryResponse(serializers.Serializer):
    orders_by_status = serializers.DictField(child=serializers.IntegerField())
    open_refunds = serializers.IntegerField()
    shipments_in_transit = serializers.IntegerField()


class SettingsResponse(serializers.Serializer):
    campaign = serializers.DictField(required=False)
    refund = serializers.DictField(required=False)
    money = serializers.DictField(required=False)
    tax = serializers.DictField(required=False)
    notifications = serializers.DictField(required=False)


class SettingGroupResponse(serializers.Serializer):
    group = serializers.CharField()
    payload = serializers.DictField()


# --- Auth: sessions, reset, invite preview, phone entry -------------------
class RevokeOthersResponse(serializers.Serializer):
    revoked = serializers.IntegerField(help_text="Number of other sessions signed out.")


class ResetConfirmResponse(serializers.Serializer):
    token = serializers.CharField(help_text="New session token (auto-login after reset).")
    expires_at = serializers.DateTimeField(required=False, help_text="Token idle-expiry.")
    sessions_revoked = serializers.IntegerField(
        help_text="How many existing sessions were signed out.")


class PhoneEntryResponse(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=["login", "verify", "signup"],
        help_text="login = code sent, go to OTP; verify = unverified account, code "
                  "resent; signup = unknown number, collect full_name.")
    resend_available_in = serializers.IntegerField()
    masked_phone = serializers.CharField(allow_null=True)


class _RoleBrief(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class _InviterBrief(serializers.Serializer):
    full_name = serializers.CharField()
    email = serializers.EmailField()


class InvitePreviewResponse(serializers.Serializer):
    email = serializers.EmailField()
    role = _RoleBrief()
    invited_by = _InviterBrief(allow_null=True)
    expires_at = serializers.DateTimeField()
    status = serializers.CharField()


class UploadSignatureResponse(serializers.Serializer):
    """Signed Cloudinary direct-upload params. POST these (plus the file) as
    multipart/form-data to `upload_url`; store the returned `secure_url`."""
    cloud_name = serializers.CharField()
    api_key = serializers.CharField()
    timestamp = serializers.IntegerField()
    folder = serializers.CharField()
    signature = serializers.CharField()
    upload_url = serializers.URLField()


# --- Admin list facets ----------------------------------------------------
class _FacetCount(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    count = serializers.IntegerField()


class CampaignFacetsResponse(serializers.Serializer):
    status = serializers.DictField(child=serializers.IntegerField())
    category = _FacetCount(many=True)
    supplier = _FacetCount(many=True)


# --- Settings schema (typed per-key form metadata) ------------------------
class SettingFieldSchema(serializers.Serializer):
    key = serializers.CharField()
    type = serializers.ChoiceField(
        choices=["boolean", "integer", "number", "string", "choice"])
    label = serializers.CharField()
    default = serializers.JSONField()
    value = serializers.JSONField(help_text="Current effective value.")
    help = serializers.CharField(required=False)
    unit = serializers.CharField(required=False)
    choices = serializers.ListField(child=serializers.CharField(), required=False)
    min = serializers.FloatField(required=False)
    max = serializers.FloatField(required=False)
    step = serializers.FloatField(required=False)


class SettingGroupSchema(serializers.Serializer):
    group = serializers.CharField()
    label = serializers.CharField()
    fields = SettingFieldSchema(many=True)


class AudienceReach(serializers.Serializer):
    channel = serializers.CharField()
    size = serializers.IntegerField()
    list_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(required=False)
    unit_cost_ghs = serializers.CharField(required=False)
