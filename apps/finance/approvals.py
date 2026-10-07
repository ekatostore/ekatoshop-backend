"""
Two-person rule for large money actions (Refunds > second approver from, default
GHS 10,000): recording a payment, sending a refund, or turning a refund into store
credit. The first person's action is recorded as a pending approval; it runs only
when a DIFFERENT staff member with approve rights on refunds & payouts approves.
Automatic paths (instant refunds, the batch returning failed-campaign money to its
source) are not people's decisions and are not gated.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.common.money import to_money

from .models import MoneyApproval


def threshold():
    from apps.platform.services import get_setting
    return to_money(Decimal(str(get_setting("refund", "second_approval_from", 10000))))


def needed(amount, actor):
    return actor is not None and to_money(Decimal(str(amount))) >= threshold()


def request(kind, *, target_id, target_ref, amount, actor, payload=None):
    """Record the first person's request (one pending per kind + target)."""
    existing = MoneyApproval.objects.filter(kind=kind, target_id=target_id, status="pending").first()
    if existing:
        return existing
    approval = MoneyApproval.objects.create(kind=kind, target_id=target_id, target_ref=target_ref,
                                            amount=to_money(Decimal(str(amount))), payload=payload or {},
                                            requested_by=actor)
    from apps.platform.services import record_audit
    record_audit("approval_requested", actor=actor, target_type="approval", target_id=approval.id,
                 target_ref=target_ref, metadata={"kind": kind, "amount": str(approval.amount)})
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.approval_needed, approval)
    return approval


@transaction.atomic
def decide(approval_id, actor, *, approve=True, note=""):
    from apps.accounts.permissions import has_area_permission
    approval = MoneyApproval.objects.select_for_update().select_related("requested_by").get(id=approval_id)
    if approval.status != "pending":
        raise ValidationError({"approval": f"Already {approval.status}."})
    if approval.requested_by_id == actor.id:
        raise PermissionDenied("A different person must approve this - that's the point of a second approver.")
    if not has_area_permission(actor, "refunds_payouts", "approve"):
        raise PermissionDenied("You can't approve money actions.")
    approval.status = "approved" if approve else "rejected"
    approval.decided_by, approval.decided_at, approval.note = actor, timezone.now(), note[:500]
    approval.save(update_fields=["status", "decided_by", "decided_at", "note", "updated_at"])
    from apps.platform.services import record_audit
    record_audit(f"approval_{approval.status}", actor=actor, target_type="approval", target_id=approval.id,
                 target_ref=approval.target_ref,
                 metadata={"kind": approval.kind, "amount": str(approval.amount),
                           "requested_by": approval.requested_by.email})
    if approve:
        _execute(approval, actor)
    return approval


def _execute(approval, approver):
    from . import services
    if approval.kind == "manual_payment":
        from apps.orders import services as order_services
        from apps.orders.models import Order
        p = dict(approval.payload)
        if p.get("amount") is not None:
            p["amount"] = Decimal(str(p["amount"]))
        if p.get("paid_at"):
            from django.utils.dateparse import parse_datetime
            p["paid_at"] = parse_datetime(p["paid_at"])
        order_services.record_manual_payment(Order.objects.get(id=approval.target_id), approval.requested_by, **p)
    elif approval.kind == "refund":
        services.process_refund(approval.target_id, approver)
    elif approval.kind == "store_credit":
        services.resolve_refund(approval.target_id, "store_credit", approver, note=approval.payload.get("note", ""))
