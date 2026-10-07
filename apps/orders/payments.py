"""
Paystack payment attempts for an order: redirect/inline card, in-app MoMo
prompt (Charge API), saved card, and Pay with Transfer. One order can have
several attempts; starting a new one abandons the previous pending one.
"""
import logging
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.errors import api_error  # noqa: F401  (re-exported for views)
from apps.common.money import to_money

from . import enums, paystack
from .models import Order, Payment, SavedCard

logger = logging.getLogger("ekatostore.orders")

MOMO_PROVIDERS = {"mtn": "MTN MoMo", "vod": "Telecel Cash", "atl": "AirtelTigo Money"}
PROMPT_TTL = timedelta(minutes=3)
TRANSFER_TTL = timedelta(minutes=30)


_LABEL_TO_CHARGE = {"MTN MoMo": "mtn", "Telecel Cash": "vod", "AirtelTigo Money": "atl"}


def momo_provider_code(phone):
    """Paystack Charge API provider (mtn | vod | atl) from the number's prefix."""
    from apps.common.text import momo_provider
    return _LABEL_TO_CHARGE.get(momo_provider(phone)[1])


def _email(customer):
    return customer.email or f"{customer.phone.lstrip('+')}@buyers.ekatostore.com"


def _pesewas(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


def _new_payment(order, amount, *, method, channel):
    return Payment.objects.create(
        order=order, channel=channel, amount=to_money(amount), method=method,
        idempotency_key=uuid.uuid4().hex, paystack_reference=f"eks_{secrets.token_hex(12)}")


def abandon_pending(order, *, except_id=None, purpose="order"):
    qs = order.payments.filter(status=enums.PaymentStatus.PENDING, quantity_delta=0,
                               purpose=purpose)
    if except_id:
        qs = qs.exclude(id=except_id)
    return qs.update(status=enums.PaymentStatus.ABANDONED, failure_reason="superseded")


def amount_due(order):
    return to_money(order.total_amount - (order.wallet_applied or 0))


def start_attempt(order, *, method, phone=None, provider=None, saved_card_id=None,
                  payment=None):
    """Start (or restart) paying for `order`. Returns the Payment. `payment` reuses
    the pending row checkout just created; otherwise a new attempt is made."""
    customer = order.customer
    purpose = payment.purpose if payment is not None else "order"
    due = to_money(payment.amount) if purpose != "order" else amount_due(order)
    if due <= 0:
        raise ValidationError({"order": "Nothing left to pay on this order."})
    channel = {"momo": enums.PaymentChannel.MOBILE_MONEY, "transfer": enums.PaymentChannel.BANK
               }.get(method, enums.PaymentChannel.CARD_HOSTED)
    with transaction.atomic():
        if payment is None:
            payment = _new_payment(order, due, method=method, channel=channel)
        else:
            payment.method, payment.channel = method, channel
            payment.save(update_fields=["method", "channel", "updated_at"])
        abandon_pending(order, except_id=payment.id, purpose=purpose)
    meta = {"order_code": order.code, "order_id": str(order.id)}
    try:
        if method == "momo":
            if saved_card_id and not phone:            # a verified saved MoMo wallet
                from .models import SavedMomo
                w = SavedMomo.objects.filter(id=saved_card_id, customer=customer,
                                             verified_at__isnull=False).first()
                if w:
                    phone, provider = w.phone, provider or w.provider
            phone = phone or customer.phone
            provider = (provider or momo_provider_code(phone) or "").lower()
            if provider not in MOMO_PROVIDERS:
                raise ValidationError({"provider": "Choose mtn, vod (Telecel) or atl (AirtelTigo)."})
            local = "0" + phone.lstrip("+")[3:] if phone.startswith("+233") else phone
            data = paystack.charge_mobile_money(
                email=_email(customer), amount_pesewas=_pesewas(due),
                reference=payment.paystack_reference, phone=local, provider=provider,
                metadata=meta)
            payment.provider = MOMO_PROVIDERS[provider]
            payment.payer_phone = phone
            payment.expires_at = timezone.now() + PROMPT_TTL
        elif method == "transfer":
            expires = timezone.now() + TRANSFER_TTL
            data = paystack.charge_bank_transfer(
                email=_email(customer), amount_pesewas=_pesewas(due),
                reference=payment.paystack_reference,
                expires_at_iso=expires.strftime("%Y-%m-%dT%H:%M:%SZ"), metadata=meta)
            acct = data.get("bank_transfer") or data
            bank = acct.get("bank") or {}
            payment.transfer_details = {
                "bank": bank.get("name") if isinstance(bank, dict) else bank,
                "account_name": acct.get("account_name"),
                "account_number": acct.get("account_number"),
                "amount": str(due), "expires_at": acct.get("account_expires_at")
                or expires.isoformat()}
            payment.expires_at = expires
            order.price_held_until = max(order.price_held_until or expires, expires)
            order.save(update_fields=["price_held_until", "updated_at"])
        elif method == "saved_card":
            card = SavedCard.objects.filter(id=saved_card_id, customer=customer).first()
            if not card:
                raise ValidationError({"authorization_id": "Unknown saved card."})
            data = paystack.charge_authorization(
                email=card.email or _email(customer), amount_pesewas=_pesewas(due),
                reference=payment.paystack_reference,
                authorization_code=card.authorization_code, metadata=meta)
            payment.provider = (card.brand or "Card").title()
            payment.card_last4 = card.last4
        else:                                  # card: inline popup / redirect
            data = paystack.initialize_transaction(
                email=_email(customer), amount_pesewas=_pesewas(due),
                reference=payment.paystack_reference, channel="card", metadata=meta)
            payment.charge_status = "open"
            payment.transfer_details = {"access_code": data.get("access_code"),
                                        "authorization_url": data.get("authorization_url")}
            payment.save(update_fields=["charge_status", "transfer_details", "updated_at"])
            return payment
    except paystack.PaystackError as exc:
        payment.status = enums.PaymentStatus.FAILED
        payment.failure_reason = str(exc)[:255]
        payment.save(update_fields=["status", "failure_reason", "updated_at"])
        return payment
    apply_charge_result(payment, data)
    return payment


def apply_charge_result(payment, data):
    """Store a Charge API response; confirm on success (amount checked)."""
    st = (data.get("status") or "").lower()
    payment.charge_status = st[:20]
    payment.display_text = (data.get("display_text") or data.get("message") or "")[:255]
    fields = ["charge_status", "display_text", "provider", "card_last4", "expires_at",
              "transfer_details", "payer_phone", "updated_at"]
    if st in ("failed", "abandoned", "reversed"):
        payment.status = enums.PaymentStatus.FAILED
        payment.failure_reason = (data.get("gateway_response") or data.get("message")
                                  or "Payment failed")[:255]
        fields += ["status", "failure_reason"]
    payment.save(update_fields=fields)
    if st == "success":
        confirm_from_paystack(payment, data)


def amount_ok(payment, data):
    try:
        paid = int(data.get("amount"))
    except (TypeError, ValueError):
        return False
    currency = (data.get("currency") or "GHS").upper()
    return paid == _pesewas(payment.amount) and currency == "GHS"


def confirm_from_paystack(payment, data):
    """The one door from Paystack into confirm_payment: amount and currency must
    equal this payment's, or the payment is held for review instead."""
    from . import services
    if not amount_ok(payment, data):
        _amount_mismatch(payment, data)
        return False
    fees = data.get("fees")
    fee = Decimal(str(fees)) / 100 if fees is not None else None
    auth = data.get("authorization") or {}
    provider, provider_ref, last4 = services.paystack_payment_details(data)
    services.confirm_payment(payment.id, gateway_fee=fee,
                             authorization_code=auth.get("authorization_code", ""),
                             provider=provider or payment.provider,
                             provider_reference=provider_ref, card_last4=last4)
    momo_no = (auth.get("mobile_money_number") or (data.get("customer") or {}).get("phone")
               if (data.get("channel") or auth.get("channel")) == "mobile_money" else "")
    if momo_no and not payment.payer_phone:
        type(payment).objects.filter(pk=payment.pk).update(payer_phone=str(momo_no)[:20])
    save_card(payment, data)
    return True


def _amount_mismatch(payment, data):
    from apps.platform.services import record_audit
    payment.failure_reason = (f"amount mismatch: paid {data.get('amount')} "
                              f"{data.get('currency')}, expected {_pesewas(payment.amount)} GHS")
    payment.save(update_fields=["failure_reason", "updated_at"])
    order = payment.order
    order.is_held = True
    order.hold_reason = "Paystack amount/currency didn't match the order - review."
    order.save(update_fields=["is_held", "hold_reason", "updated_at"])
    record_audit("payment_amount_mismatch", actor=None, target_type="order",
                 target_id=order.id, target_ref=order.code,
                 metadata={"reference": payment.paystack_reference,
                           "paid": data.get("amount"), "currency": data.get("currency"),
                           "expected_pesewas": _pesewas(payment.amount)})
    logger.warning("Paystack amount mismatch on %s", payment.paystack_reference)
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.payment_mismatch, order, payment.failure_reason)


def save_card(payment, data):
    auth = data.get("authorization") or {}
    if (data.get("channel") or auth.get("channel")) != "card" or not auth.get("reusable"):
        return None
    sig = auth.get("signature") or ""
    if not sig or not auth.get("authorization_code"):
        return None
    customer = payment.order.customer
    card, _ = SavedCard.objects.update_or_create(
        customer=customer, signature=sig,
        defaults={"authorization_code": auth["authorization_code"],
                  "brand": (auth.get("card_type") or auth.get("brand") or "").strip()[:20],
                  "last4": (auth.get("last4") or "")[-4:], "exp_month": str(auth.get("exp_month") or "")[:2],
                  "exp_year": str(auth.get("exp_year") or "")[:4],
                  "bank": (auth.get("bank") or "")[:80],
                  "email": (data.get("customer") or {}).get("email") or _email(customer)})
    return card


def refresh(payment):
    """Poll support: while pending, ask Paystack (at most every 5 s) so a slow
    webhook doesn't leave the buyer waiting. Returns the payment."""
    if payment.status != enums.PaymentStatus.PENDING or payment.quantity_delta:
        return payment
    now = timezone.now()
    if payment.last_verified_at and now - payment.last_verified_at < timedelta(seconds=5):
        return payment
    payment.last_verified_at = now
    payment.save(update_fields=["last_verified_at", "updated_at"])
    try:
        data = paystack.verify_transaction(payment.paystack_reference)
    except Exception:  # noqa: BLE001 - Paystack hiccup: keep polling
        return payment
    st = (data.get("status") or "").lower()
    if st == "success":
        confirm_from_paystack(payment, data)
    elif st in ("failed", "reversed"):
        payment.status = enums.PaymentStatus.FAILED
        payment.failure_reason = (data.get("gateway_response") or "Payment failed")[:255]
        payment.save(update_fields=["status", "failure_reason", "updated_at"])
    elif st == "abandoned" and payment.expires_at and payment.expires_at < now:
        payment.status = enums.PaymentStatus.ABANDONED
        payment.save(update_fields=["status", "updated_at"])
    payment.refresh_from_db()
    return payment


def public_status(payment):
    return {enums.PaymentStatus.SUCCEEDED: "success", enums.PaymentStatus.FAILED: "failed",
            enums.PaymentStatus.ABANDONED: "abandoned"}.get(payment.status, "pending")


def payment_payload(payment):
    out = {"reference": payment.paystack_reference, "method": payment.method or None,
           "status": public_status(payment), "charge_status": payment.charge_status or None,
           "display_text": payment.display_text or None, "expires_at": payment.expires_at,
           "amount": str(payment.amount), "provider": payment.provider or None,
           "failure_reason": payment.failure_reason or None, "order_id": str(payment.order_id)}
    td = payment.transfer_details or {}
    if payment.method == "transfer":
        out["transfer"] = td
    if td.get("access_code"):
        out["access_code"] = td["access_code"]
        out["authorization_url"] = td.get("authorization_url")
    return out
