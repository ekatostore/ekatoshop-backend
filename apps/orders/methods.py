"""
Saved payment methods: cards and MoMo wallets, each proven with a ₵1 charge
that is refunded automatically once it succeeds.
  MoMo: in-app prompt (Charge API) -> SavedMomo.verified_at
  Card: Paystack popup (access_code) -> SavedCard from the authorisation
"""
import logging
import secrets

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import paystack
from .models import MethodVerification, SavedCard, SavedMomo
from .payments import MOMO_PROVIDERS, _email, momo_provider_code

logger = logging.getLogger("ekatostore.orders")
ONE_CEDI = 100          # pesewas


def _ref():
    return f"vfy_{secrets.token_hex(12)}"


def start_momo(customer, phone, provider=None):
    from apps.accounts.services import normalize_phone
    phone = normalize_phone(phone)
    MAX_WALLETS = 3                      # payment wallets per account (compared normalised)
    if (SavedMomo.objects.filter(customer=customer).count() >= MAX_WALLETS
            and not SavedMomo.objects.filter(customer=customer, phone=phone).exists()):
        raise ValidationError({"phone": f"You can save up to {MAX_WALLETS} MoMo wallets. Remove one first."})
    provider = (provider or momo_provider_code(phone) or "").lower()
    if provider not in MOMO_PROVIDERS:
        raise ValidationError({"provider": "Choose mtn, vod (Telecel) or atl (AirtelTigo)."})
    wallet, _ = SavedMomo.objects.get_or_create(customer=customer, phone=phone,
                                                defaults={"provider": provider})
    if wallet.provider != provider:
        wallet.provider = provider
        wallet.save(update_fields=["provider", "updated_at"])
    v = MethodVerification.objects.create(customer=customer, kind="momo", reference=_ref(),
                                          saved_momo=wallet)
    local = "0" + phone[4:] if phone.startswith("+233") else phone
    try:
        data = paystack.charge_mobile_money(email=_email(customer), amount_pesewas=ONE_CEDI,
                                            reference=v.reference, phone=local, provider=provider,
                                            metadata={"purpose": "verify_momo"})
    except paystack.PaystackError as exc:
        v.status, v.failure_reason = "failed", str(exc)[:255]
        v.save(update_fields=["status", "failure_reason", "updated_at"])
        return v
    _apply(v, data)
    return v


def start_card(customer):
    v = MethodVerification.objects.create(customer=customer, kind="card", reference=_ref())
    data = paystack.initialize_transaction(email=_email(customer), amount_pesewas=ONE_CEDI,
                                           reference=v.reference, channel="card",
                                           metadata={"purpose": "verify_card"})
    v.access_code = data.get("access_code") or ""
    v.save(update_fields=["access_code", "updated_at"])
    return v


def _apply(v, data):
    st = (data.get("status") or "").lower()
    v.charge_status = st[:20]
    v.display_text = (data.get("display_text") or data.get("message") or "")[:255]
    if st in ("failed", "abandoned", "reversed"):
        v.status = "failed"
        v.failure_reason = (data.get("gateway_response") or "Verification failed")[:255]
    v.save(update_fields=["charge_status", "display_text", "status", "failure_reason",
                          "updated_at"])
    if st == "success":
        verification_succeeded(v.reference, data)


@transaction.atomic
def verification_succeeded(reference, data):
    """₵1 went through: save / verify the method, then refund the ₵1. Idempotent."""
    v = MethodVerification.objects.select_for_update().filter(reference=reference).first()
    if v is None or v.status == "success":
        return v
    if int(data.get("amount") or 0) != ONE_CEDI:
        v.status, v.failure_reason = "failed", "unexpected amount"
        v.save(update_fields=["status", "failure_reason", "updated_at"])
        return v
    v.status = "success"
    v.save(update_fields=["status", "updated_at"])
    auth = data.get("authorization") or {}
    if v.kind == "momo" and v.saved_momo_id:
        w = v.saved_momo
        w.verified_at = timezone.now()
        w.account_name = (auth.get("account_name") or (data.get("customer") or {}).get("first_name")
                          or w.account_name or "")[:120]
        if not SavedMomo.objects.filter(customer=v.customer, is_default=True).exists() and \
                not SavedCard.objects.filter(customer=v.customer, is_default=True).exists():
            w.is_default = True
        w.save(update_fields=["verified_at", "account_name", "is_default", "updated_at"])
    elif v.kind == "card" and auth.get("reusable") and auth.get("signature"):
        SavedCard.objects.update_or_create(
            customer=v.customer, signature=auth["signature"],
            defaults={"authorization_code": auth.get("authorization_code", ""),
                      "brand": (auth.get("card_type") or auth.get("brand") or "").strip()[:20],
                      "last4": (auth.get("last4") or "")[-4:],
                      "exp_month": str(auth.get("exp_month") or "")[:2],
                      "exp_year": str(auth.get("exp_year") or "")[:4],
                      "bank": (auth.get("bank") or "")[:80],
                      "email": (data.get("customer") or {}).get("email") or _email(v.customer)})
    transaction.on_commit(lambda: refund_verification(v.reference))
    return v


def refund_verification(reference):
    from apps.finance import paystack_transfers
    v = MethodVerification.objects.filter(reference=reference, refunded=False,
                                          status="success").first()
    if not v:
        return
    try:
        paystack_transfers.create_refund(transaction_reference=reference,
                                         amount_pesewas=ONE_CEDI)
        MethodVerification.objects.filter(pk=v.pk).update(refunded=True)
    except Exception:  # noqa: BLE001 - retried by the next poll / webhook replay
        logger.exception("₵1 verification refund failed for %s", reference)


def refresh(v):
    """Poll support for the prompt / popup screens."""
    if v.status == "pending":
        try:
            data = paystack.verify_transaction(v.reference)
        except Exception:  # noqa: BLE001
            return v
        st = (data.get("status") or "").lower()
        if st == "success":
            verification_succeeded(v.reference, data)
            refund_verification(v.reference)        # idempotent; on_commit may not have run
        elif st in ("failed", "reversed"):
            v.status = "failed"
            v.failure_reason = (data.get("gateway_response") or "Verification failed")[:255]
            v.save(update_fields=["status", "failure_reason", "updated_at"])
        v.refresh_from_db()
    elif v.status == "success" and not v.refunded:
        refund_verification(v.reference)
        v.refresh_from_db()
    return v


def verification_payload(v):
    out = {"reference": v.reference, "kind": v.kind, "status": v.status,
           "charge_status": v.charge_status or None, "display_text": v.display_text or None,
           "failure_reason": v.failure_reason or None, "refunded": v.refunded}
    if v.kind == "card":
        out["access_code"] = v.access_code or None
    if v.saved_momo_id:
        out["method_id"] = str(v.saved_momo_id)
    return out


def list_methods(customer):
    from apps.common.text import mask_phone
    out = [{"id": str(m.id), "type": "momo", "provider": MOMO_PROVIDERS.get(m.provider, m.provider),
            "provider_code": m.provider, "masked": mask_phone(m.phone),
            "account_name": m.account_name or None, "is_default": m.is_default}
           for m in SavedMomo.objects.filter(customer=customer, verified_at__isnull=False)]
    out += [{"id": str(c.id), "type": "card", "brand": c.brand, "last4": c.last4,
             "exp_month": c.exp_month, "exp_year": c.exp_year, "bank": c.bank,
             "is_default": c.is_default}
            for c in SavedCard.objects.filter(customer=customer)]
    return out


def find(customer, method_id):
    return (SavedMomo.objects.filter(customer=customer, id=method_id).first()
            or SavedCard.objects.filter(customer=customer, id=method_id).first())


def set_default(customer, obj):
    SavedMomo.objects.filter(customer=customer).update(is_default=False)
    SavedCard.objects.filter(customer=customer).update(is_default=False)
    type(obj).objects.filter(pk=obj.pk).update(is_default=True)
