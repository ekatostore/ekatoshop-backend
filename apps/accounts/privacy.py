"""
Ghana Data Protection Act: customers can download their data and delete their account.
Deletion anonymises the person and removes saved details; order and payment records are
kept for accounting (as the law requires) with street addresses and paying numbers removed.
"""
import uuid

from django.db import transaction
from django.utils import timezone

OPEN_ORDER = ("awaiting_moq", "ordered", "in_transit")
OPEN_REFUND = ("queued", "processing", "failed")


def _iso(v):
    return v.isoformat() if v else None


def export_data(c):
    from apps.engagement.models import CustomerAddress
    from apps.finance.models import Refund
    from apps.orders.models import Order, Payment
    orders = Order.objects.filter(customer=c).select_related("campaign").order_by("-created_at")
    return {
        "exported_at": timezone.now().isoformat(),
        "profile": {"name": c.full_name, "phone": c.phone, "email": c.email,
                    "payout_number": c.momo_payout_number, "wallet_balance": str(c.wallet_balance),
                    "joined": _iso(c.created_at)},
        "addresses": [{"label": a.label, "line1": a.line1, "line2": a.line2, "area": a.area, "city": a.city,
                       "region": getattr(a, "region", ""), "contact_phone": a.contact_phone}
                      for a in CustomerAddress.objects.filter(customer=c)],
        "orders": [{"code": o.code, "product": o.campaign.title, "quantity": o.quantity,
                    "total": str(o.total_amount), "status": o.status, "placed": _iso(o.created_at),
                    "delivered": _iso(o.delivered_at), "ship_to": o.ship_to_snapshot} for o in orders],
        "payments": [{"order": p.order.code, "amount": str(p.amount), "status": p.status, "method": p.method,
                      "provider": p.provider, "paid": _iso(p.paid_at)}
                     for p in Payment.objects.filter(order__customer=c).select_related("order")],
        "refunds": [{"code": r.code, "order": r.order.code, "amount": str(r.amount), "status": r.status,
                     "created": _iso(r.created_at)} for r in Refund.objects.filter(order__customer=c).select_related("order")],
    }


def blockers(c):
    """Why the account can't be deleted yet ([] = it can)."""
    from apps.finance.models import Refund
    from apps.orders.models import Order
    out = []
    if Order.objects.filter(customer=c, status__in=OPEN_ORDER).exists():
        out.append("You have an order in progress. You can delete your account once it's delivered or cancelled.")
    if Refund.objects.filter(order__customer=c, status__in=OPEN_REFUND).exists():
        out.append("A refund is still on its way to you.")
    if (c.wallet_balance or 0) > 0:
        out.append("You still have Ekatostore wallet credit. Use it, or contact support about it first.")
    return out


@transaction.atomic
def delete_account(c):
    from apps.engagement.models import CustomerAddress, SavedCampaign
    from apps.orders.models import Order, Payment, SavedCard, SavedMomo
    from apps.platform.services import record_audit

    from .models import CustomerSession
    if blockers(c):
        return False
    old_ref = c.phone
    CustomerAddress.objects.filter(customer=c).delete()
    SavedMomo.objects.filter(customer=c).delete()
    SavedCard.objects.filter(customer=c).delete()
    SavedCampaign.objects.filter(customer=c).delete()
    CustomerSession.objects.filter(customer=c).delete()
    for o in Order.objects.filter(customer=c):
        snap = o.ship_to_snapshot or {}
        o.ship_to_snapshot = {k: snap.get(k) for k in ("region", "city") if snap.get(k)}
        o.save(update_fields=["ship_to_snapshot", "updated_at"])
    Payment.objects.filter(order__customer=c).update(payer_phone="")
    c.full_name = "Deleted customer"
    c.phone = f"del-{uuid.uuid4().hex[:16]}"
    c.email = ""
    c.momo_payout_number = ""
    c.avatar_url = ""
    c.password = ""                 # no password sign-in
    c.google_sub = None             # no Google sign-in back into it
    c.is_suspended = True           # and no sign-in at all
    c.payout_hold_until = c.payout_set_at = None
    c.save()
    record_audit("customer_deleted", actor=None, target_type="customer", target_id=c.id,
                 target_ref=f"{old_ref[:6]}…", metadata={"via": "self_service"})
    return True
