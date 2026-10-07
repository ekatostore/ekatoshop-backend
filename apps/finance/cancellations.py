"""
"Undo cancel": a buyer's cancellation is requested first and only happens after
CANCEL_UNDO_MINUTES (default 5), so an accidental tap costs nothing - no refund has
started, no ledger entry to reverse. finalize() runs it (a task at the deadline, plus a
sweep every minute in case the worker was busy). If the group reached its target
meanwhile, the cancellation can't happen and the buyer is told.
"""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone


def window():
    return timedelta(minutes=int(getattr(settings, "CANCEL_UNDO_MINUTES", 5)))


def undo_until(order):
    return order.cancel_requested_at + window() if order.cancel_requested_at else None


def request(order, reason="", to_wallet=False):
    order.cancel_requested_at = timezone.now()
    order.cancel_request_reason = (reason or "")[:1000]
    order.cancel_request_to_wallet = bool(to_wallet)
    order.save(update_fields=["cancel_requested_at", "cancel_request_reason", "cancel_request_to_wallet",
                              "updated_at"])
    from .tasks import finalize_cancellation
    transaction.on_commit(lambda: finalize_cancellation.apply_async(
        args=[str(order.id)], countdown=int(window().total_seconds()) + 2))
    return undo_until(order)


def undo(order):
    if not order.cancel_requested_at:
        return False
    if timezone.now() > undo_until(order):
        return False
    order.cancel_requested_at = None
    order.save(update_fields=["cancel_requested_at", "updated_at"])
    return True


def finalize(order_id):
    """Cancel for real if still requested and the window has passed. Returns the refund or None."""
    from apps.campaigns.models import Campaign
    from apps.orders.models import Order

    from . import services
    with transaction.atomic():
        o = Order.objects.select_for_update().select_related("customer").filter(id=order_id).first()
        if not o or not o.cancel_requested_at or timezone.now() < undo_until(o):
            return None
        c = Campaign.objects.select_for_update().get(id=o.campaign_id)
        o.cancel_requested_at = None
        o.save(update_fields=["cancel_requested_at", "updated_at"])
        if c.status == "target_met" or o.escrow_state != "held" or o.status != "awaiting_moq":
            from apps.notifications.models import FeedItem
            FeedItem.objects.get_or_create(
                dedupe_key=f"cancel_too_late:{o.id}",
                defaults={"customer": o.customer, "kind": "cancel_too_late", "category": "orders",
                          "title": f"Order {o.code} wasn't cancelled",
                          "body": "The group reached its target before your cancellation went through, "
                                  "so the supplier order is going out.",
                          "link_type": "order", "link_id": o.id})
            return None
        return services.cancel_order(o, o.customer, reason=o.cancel_request_reason,
                                     to_wallet=o.cancel_request_to_wallet)


def sweep():
    from apps.orders.models import Order
    due = Order.objects.filter(cancel_requested_at__lte=timezone.now() - window()).values_list("id", flat=True)
    return sum(1 for oid in list(due)[:200] if finalize(oid))
