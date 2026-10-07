"""
Order risk check after payment: a high-value order (RISK_HOLD_FROM, default GHS 5,000)
from a NEW account (under 7 days old) to a NEW address (saved in the last 24 hours, or
typed at checkout) is held for a quick check - Ops calls the buyer, then releases it with
the usual hold controls. Never blocks the payment itself.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.utils import timezone


def reasons(order):
    now = timezone.now()
    out = []
    if Decimal(str(order.total_amount)) >= Decimal(str(getattr(settings, "RISK_HOLD_FROM", 5000))):
        out.append(f"high value (GHS {order.total_amount:,.0f})")
    if order.customer.created_at > now - timedelta(days=7):
        out.append("new account")
    if _new_address(order, now):
        out.append("new delivery address")
    return out


def _new_address(order, now):
    """New = no saved address older than 24 hours that matches where this order is going."""
    from apps.engagement.models import CustomerAddress
    snap = order.ship_to_snapshot or {}
    line = str(snap.get("line1") or snap.get("address") or "").strip().lower()
    older = CustomerAddress.objects.filter(customer_id=order.customer_id, created_at__lt=now - timedelta(hours=24))
    if not line:
        return not older.exists()
    return not any((a.line1 or "").strip().lower() == line for a in older)


def check(order):
    r = reasons(order)
    if len(r) < 3 or order.is_held:
        return False
    from .services import set_hold
    set_hold(order, held=True, reason="Quick check: " + ", ".join(r), reason_code="risk_check")
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.risk_hold, order, r)
    return True
