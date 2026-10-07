"""Customer: protected payout number (Account) and the 'Not you? Lock my account' link."""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.errors import api_error
from apps.common.text import mask_phone

from . import customer_security as cs
from . import services
from .auth import CustomerTokenAuthentication
from .payout import lock_account, set_payout_number
from .permissions import IsCustomer

PURPOSE = "payout"        # its own purpose: a login code can never confirm a payout change


def _verified_wallet(customer, wallet_id):
    from apps.orders.models import SavedMomo
    return SavedMomo.objects.filter(customer=customer, id=wallet_id, verified_at__isnull=False).first()


class PayoutNumberView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="My payout number and the wallets I can switch to",
                   responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from apps.orders.models import SavedMomo
        c = request.user
        wallets = SavedMomo.objects.filter(customer=c, verified_at__isnull=False).order_by("-is_default", "-created_at")
        return Response({
            "masked": mask_phone(c.momo_payout_number) if c.momo_payout_number else None,
            "hold_until": c.payout_hold_until.isoformat() if c.payout_hold_until else None,
            "needs_review": c.payout_needs_review, "frozen": c.payouts_frozen,
            "wallets": [{"id": str(w.id), "masked": mask_phone(w.phone), "provider": w.provider,
                         "current": w.phone == c.momo_payout_number} for w in wallets],
        })


class PayoutNumberStartView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Change payout number: text a code to my phone",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        c = request.user
        if c.payouts_frozen:
            return api_error("account_locked", "Your account is locked for your safety. Contact support.", 423)
        if not _verified_wallet(c, (request.data or {}).get("wallet_id")):
            return api_error("wallet_not_verified", "Choose one of your saved wallets that passed the 1-cedi check.", 400)
        try:
            cooldown = cs.send_code(c.phone, PURPOSE, request)
        except cs.SendRefused as exc:
            return api_error(exc.code, exc.detail, exc.status, **exc.extra)
        return Response({"masked_phone": mask_phone(c.phone), "resend_available_in": cooldown})


class PayoutNumberConfirmView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Change payout number: confirm with the code",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        c = request.user
        d = request.data or {}
        wallet = _verified_wallet(c, d.get("wallet_id"))
        if not wallet:
            return api_error("wallet_not_verified", "Choose one of your saved wallets that passed the 1-cedi check.", 400)
        outcome = services.verify_otp(c.phone, PURPOSE, str(d.get("code", "")).strip())
        if outcome != services.OTPResult.OK:
            return api_error("invalid_code", "That code is wrong or has expired. Ask for a new one.", 400)
        set_payout_number(c, wallet.phone, via="account", account_name=wallet.account_name)
        c.refresh_from_db()
        return Response({"masked": mask_phone(c.momo_payout_number),
                         "hold_until": c.payout_hold_until.isoformat() if c.payout_hold_until else None,
                         "needs_review": c.payout_needs_review})


class LockAccountView(APIView):
    """'Not you?' link from an SMS: works signed out (the owner may be locked out)."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Account"], summary="Lock my account (from the 'Not you?' link)",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        if not lock_account(str((request.data or {}).get("token", ""))):
            return api_error("invalid_link", "This link is invalid or has expired. Contact support.", 400)
        return Response({"detail": "Locked. You've been signed out everywhere and payouts are frozen."})


class StepUpStartView(APIView):
    """Checkout on a new device: text a code to the account's phone."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Confirm it's you: send a code", request=None,
                   responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from .stepup import PURPOSE as STEP
        try:
            cooldown = cs.send_code(request.user.phone, STEP, request)
        except cs.SendRefused as exc:
            return api_error(exc.code, exc.detail, exc.status, **exc.extra)
        return Response({"masked_phone": mask_phone(request.user.phone), "resend_available_in": cooldown})


class StepUpConfirmView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Confirm it's you: check the code", request=OpenApiTypes.OBJECT,
                   responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from django.utils import timezone

        from .stepup import PURPOSE as STEP
        outcome = services.verify_otp(request.user.phone, STEP, str((request.data or {}).get("code", "")).strip())
        if outcome != services.OTPResult.OK:
            return api_error("invalid_code", "That code is wrong or has expired. Ask for a new one.", 400)
        if request.auth is not None:
            request.auth.step_up_at = timezone.now()
            request.auth.save(update_fields=["step_up_at"])
        return Response({"confirmed": True})


class ExportDataView(APIView):
    """Download my data (JSON)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Download my data", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from .privacy import export_data
        resp = Response(export_data(request.user))
        resp["Content-Disposition"] = 'attachment; filename="ekatostore-my-data.json"'
        return resp


class DeleteAccountStartView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Delete my account: check, then text a code",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from .privacy import blockers
        why = blockers(request.user)
        if why:
            return api_error("cannot_delete_yet", " ".join(why), 409, reasons=why)
        try:
            cooldown = cs.send_code(request.user.phone, "delete", request)
        except cs.SendRefused as exc:
            return api_error(exc.code, exc.detail, exc.status, **exc.extra)
        return Response({"masked_phone": mask_phone(request.user.phone), "resend_available_in": cooldown})


class DeleteAccountConfirmView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Delete my account: confirm with the code",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from .privacy import delete_account
        c = request.user
        outcome = services.verify_otp(c.phone, "delete", str((request.data or {}).get("code", "")).strip())
        if outcome != services.OTPResult.OK:
            return api_error("invalid_code", "That code is wrong or has expired. Ask for a new one.", 400)
        if not delete_account(c):
            return api_error("cannot_delete_yet", "Something is still open on your account.", 409)
        return Response({"deleted": True})


ACTIVITY = {"payout_number_updated": "Payout number changed", "customer_locked": "Account locked ('Not you?')",
            "customer_unlocked": "Account unlocked by Ekatostore", "payout_number_approved": "Payout number approved"}


class AccountActivityView(APIView):
    """Customer Security page: recent changes to my account (devices come from customer/sessions/)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Recent changes to my account", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from apps.platform.models import AuditLog
        rows = (AuditLog.objects.filter(target_type="customer", target_id=request.user.id, action__in=list(ACTIVITY))
                .order_by("-occurred_at")[:20])
        return Response([{"what": ACTIVITY[r.action], "at": r.occurred_at.isoformat()} for r in rows])

