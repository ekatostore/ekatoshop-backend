"""
Proof of delivery. When a shipment reaches its final stage, each order becomes ready for
handover with a 6-digit code that only the buyer has (in their order page and by SMS).
Staff enter it to mark the order delivered - evidence for "not received" claims and
Paystack disputes. 5 wrong codes stop it (and alert staff). HANDOVER_CODE_REQUIRED=False
keeps the old behaviour (delivered with the shipment).
"""
import hmac
import secrets

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

MAX_ATTEMPTS = 5


def required():
    return bool(getattr(settings, "HANDOVER_CODE_REQUIRED", True))


def make_ready(order_ids):
    """Shipment arrived: give each order its code and tell the buyer."""
    from apps.notifications import api as notif

    from .models import Order
    now = timezone.now()
    for o in Order.objects.filter(id__in=order_ids, ready_for_handover_at__isnull=True).select_related("customer"):
        o.handover_code = f"{secrets.randbelow(10**6):06d}"
        o.ready_for_handover_at = now
        o.handover_attempts = 0
        o.save(update_fields=["handover_code", "ready_for_handover_at", "handover_attempts", "updated_at"])
        try:
            notif.queue_direct(o.customer, "sms",
                               f"Your Ekatostore order {o.code} is ready. Give this code only when you have "
                               f"your item: {o.handover_code}",
                               dedupe_key=f"handover_code:{o.id}")
        except Exception:   # the code is also in the buyer's order page
            pass


def hand_over(order_id, code, actor):
    """Deliver with the buyer's code. A wrong code is saved as an attempt (its own
    transaction, so raising the error can't roll the count back)."""
    from apps.platform.services import record_audit

    from .models import Order, OrderEvent
    with transaction.atomic():
        o = Order.objects.select_for_update().get(id=order_id)
        if o.status == "delivered":
            raise ValidationError({"order": "Already delivered."})
        if not o.ready_for_handover_at or not o.handover_code:
            raise ValidationError({"order": "Not ready for handover yet (the shipment hasn't arrived)."})
        if o.handover_attempts >= MAX_ATTEMPTS:
            raise ValidationError({"code": "Too many wrong codes. Ask the buyer to open the order in their app and call support."})
        wrong = not hmac.compare_digest(str(code or "").strip(), o.handover_code)
        if wrong:
            o.handover_attempts += 1
            o.save(update_fields=["handover_attempts", "updated_at"])
            if o.handover_attempts >= MAX_ATTEMPTS:
                record_audit("handover_locked", actor=actor, target_type="order", target_id=o.id, target_ref=o.code,
                             metadata={"attempts": o.handover_attempts})
            left = MAX_ATTEMPTS - o.handover_attempts
        else:
            now = timezone.now()
            o.status, o.delivered_at, o.handed_over_at, o.handed_over_by = "delivered", now, now, actor
            o.save(update_fields=["status", "delivered_at", "handed_over_at", "handed_over_by", "updated_at"])
            OrderEvent.objects.create(order=o, type="handed_over", actor=actor,
                                      description="Handed over to the buyer (handover code confirmed).")
            record_audit("order_handed_over", actor=actor, target_type="order", target_id=o.id, target_ref=o.code,
                         metadata={})
    if wrong:   # after the commit, so the attempt stays counted
        raise ValidationError({"code": f"That code doesn't match. {left} tr{'y' if left == 1 else 'ies'} left."})
    return o
