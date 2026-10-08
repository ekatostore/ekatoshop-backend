"""
Refund & transfer services (Phase 7a).

All money movement here is Owner/Finance only (enforced at the views). Every
state change carries a balanced ledger posting. Refunds follow the SLA on a
Ghana working-day calendar; the batched-payout, retry and escalation jobs are
idempotent and resumable (they re-select by status, so a crash just re-runs).
"""
import logging
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

import holidays
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.campaigns.enums import CampaignStatus
from apps.common.money import to_money
from apps.common.outbox import emit
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource
from apps.orders.enums import EscrowState, OrderStatus

from . import enums
from .models import Refund, RefundBatch, Transfer

logger = logging.getLogger("ekatostore.finance")

_GH_HOLIDAYS = holidays.country_holidays("GH")


from apps.platform.audit import audited  # noqa: E402


def add_working_days(start, n):
    """Add n Ghana working days (skip weekends + public holidays)."""
    d = start
    added = 0
    while added < n:
        d = d + timedelta(days=1)
        if d.weekday() < 5 and d.date() not in _GH_HOLIDAYS:
            added += 1
    return d


def _refund_code():
    return f"RF-{2188 + Refund.objects.count()}"


def _cancel_reason_code(reason):
    """cancel_reason is a short coded column (max 30). Keep only known codes;
    free text is recorded on the order timeline instead."""
    from apps.orders.enums import CancelReason
    return reason if reason in (*CancelReason.values, "campaign_failed") else ""


@transaction.atomic
def queue_refund(order, *, actor=None, reason="", notify=True, to_wallet=False):
    """Move a held order's escrow to refunds-payable and open a refund.

    to_wallet=True credits the whole order total to the customer's wallet at
    once (refund completes immediately, resolution=store_credit) instead of
    queueing a Mobile Money payout. notify=False suppresses the refund.queued
    message (the caller sends its own)."""
    if order.escrow_state != EscrowState.HELD:
        raise ValidationError({"order": "Only a held order can be refunded here."})

    wallet_part = order.wallet_applied or Decimal("0")
    cash_part = to_money(order.total_amount - wallet_part)
    from apps.platform.services import get_setting
    sla_days = get_setting("refund", "sla_working_days", settings.REFUND_SLA_WORKING_DAYS)
    now = timezone.now()
    if to_wallet:
        refund = Refund.objects.create(
            code=_refund_code(), order=order, amount=to_money(order.total_amount),
            destination_method="wallet", status=enums.RefundStatus.COMPLETED,
            resolution=enums.RefundResolution.STORE_CREDIT, completed_at=now,
            approved_by=actor, sla_due_at=add_working_days(now, sla_days))
        legs = [ledger.debit(chart.CUSTOMER_ESCROW, order.total_amount,
                             order_id=order.id, customer_id=order.customer_id,
                             refund_id=refund.id),
                ledger.credit(chart.CUSTOMER_WALLET, order.total_amount,
                              customer_id=order.customer_id, refund_id=refund.id)]
        wallet_back = to_money(order.total_amount)
    else:
        refund = Refund.objects.create(
            code=_refund_code(), order=order, amount=cash_part,
            destination_method=order.customer.preferred_channel,
            status=(enums.RefundStatus.COMPLETED if cash_part <= 0
                    else enums.RefundStatus.QUEUED),
            completed_at=(now if cash_part <= 0 else None),
            sla_due_at=add_working_days(now, sla_days))

        # Split the reversal: cash portion -> refunds payable (paid out later);
        # wallet portion -> straight back to the wallet (never paid out as cash).
        legs = [ledger.debit(chart.CUSTOMER_ESCROW, order.total_amount,
                             order_id=order.id, customer_id=order.customer_id,
                             refund_id=refund.id)]
        if cash_part > 0:
            legs.append(ledger.credit(chart.REFUNDS_PAYABLE, cash_part,
                                      customer_id=order.customer_id, refund_id=refund.id))
        if wallet_part > 0:
            legs.append(ledger.credit(chart.CUSTOMER_WALLET, wallet_part,
                                      customer_id=order.customer_id, refund_id=refund.id))
        wallet_back = wallet_part
    ledger.post(source_type=(JournalSource.WALLET if to_wallet else JournalSource.REFUND),
                actor=actor, source_id=refund.id,
                description=f"Queue refund {refund.code} for order {order.code}",
                legs=legs)
    if wallet_back > 0:  # return reserved wallet credit (or the whole refund) to the wallet
        from apps.accounts.models import Customer
        c = Customer.objects.select_for_update().get(id=order.customer_id)
        c.wallet_balance = to_money(c.wallet_balance + wallet_back)
        c.save(update_fields=["wallet_balance", "updated_at"])
    order.escrow_state = EscrowState.REFUNDED
    order.status = OrderStatus.CANCELLED
    order.cancel_reason = _cancel_reason_code(reason) or order.cancel_reason
    order.save(update_fields=["escrow_state", "status", "cancel_reason", "updated_at"])
    if notify:
        emit("refund.store_credit" if to_wallet else "refund.queued",
             {"refund": refund.code, "order": order.code})
    return refund


@transaction.atomic
def queue_partial_refund(order, amount, *, actor=None, reason="", notify=True):
    """Refund part of a held order (quantity decrease). The order stays live.
    Cash is refunded first; anything beyond the cash paid goes back to the
    wallet the buyer used. Caller updates quantity/total and saves the order
    (this function sets order.wallet_applied on the same instance)."""
    if order.escrow_state != EscrowState.HELD:
        raise ValidationError({"order": "Only a held order can be refunded here."})
    amount = to_money(amount)
    wallet_applied = order.wallet_applied or Decimal("0")
    cash_paid = to_money(order.total_amount - wallet_applied)
    cash = min(amount, cash_paid)
    wallet_back = to_money(amount - cash)
    from apps.platform.services import get_setting
    sla_days = get_setting("refund", "sla_working_days", settings.REFUND_SLA_WORKING_DAYS)
    now = timezone.now()
    refund = Refund.objects.create(
        code=_refund_code(), order=order, amount=cash,
        destination_method=order.customer.preferred_channel,
        status=(enums.RefundStatus.COMPLETED if cash <= 0 else enums.RefundStatus.QUEUED),
        completed_at=(now if cash <= 0 else None),
        sla_due_at=add_working_days(now, sla_days))
    legs = [ledger.debit(chart.CUSTOMER_ESCROW, amount, order_id=order.id,
                         customer_id=order.customer_id, refund_id=refund.id)]
    if cash > 0:
        legs.append(ledger.credit(chart.REFUNDS_PAYABLE, cash,
                                  customer_id=order.customer_id, refund_id=refund.id))
    if wallet_back > 0:
        legs.append(ledger.credit(chart.CUSTOMER_WALLET, wallet_back,
                                  customer_id=order.customer_id, refund_id=refund.id))
    ledger.post(source_type=JournalSource.REFUND, actor=actor, source_id=refund.id,
                description=f"Partial refund {refund.code} for order {order.code}"
                            + (f" ({reason})" if reason else ""),
                legs=legs)
    if wallet_back > 0:
        from apps.accounts.models import Customer
        c = Customer.objects.select_for_update().get(id=order.customer_id)
        c.wallet_balance = to_money(c.wallet_balance + wallet_back)
        c.save(update_fields=["wallet_balance", "updated_at"])
        order.wallet_applied = to_money(wallet_applied - wallet_back)
    if notify and cash > 0:
        emit("refund.queued", {"refund": refund.code, "order": order.code})
    return refund


def _check_cancellable(order):
    if order.status == OrderStatus.CANCELLED:
        raise ValidationError({"order": "Order is already cancelled."})
    if order.campaign.status == CampaignStatus.TARGET_MET:
        raise ValidationError(
            {"order": "This group buy has reached its target; it can no longer be cancelled."})
    if order.escrow_state != EscrowState.HELD:
        raise ValidationError({"order": "Nothing to refund for this order."})


@transaction.atomic
@audited("order_cancelled_by_customer", "order", actor_arg="customer",
         ref=lambda r, a: a["order"].code, target_id=lambda r, a: a["order"].id,
         meta=lambda r, a: {"refund_code": r.code, "amount": r.amount, "reason": a.get("reason")})
def cancel_order(order, customer, reason="", to_wallet=False):
    """Customer cancellation - free while the campaign is still short of MOQ.
    Ownership is enforced by the view (someone else's order is a 404). to_wallet: the
    buyer chose instant wallet credit (only if Refunds > destination allows it)."""
    _check_cancellable(order)
    from apps.platform.services import get_setting
    to_wallet = bool(to_wallet) and get_setting("refund", "destination", "original_only") == "original_or_wallet"
    refund = queue_refund(order, actor=None, reason=reason, to_wallet=to_wallet)
    after_queue(refund)
    if reason and not _cancel_reason_code(reason):
        from apps.orders.models import OrderEvent
        OrderEvent.objects.create(order=order, type="cancelled_by_customer",
                                  description=reason[:1000])
    return refund


@transaction.atomic
@audited("order_cancelled_by_staff", "order", ref=lambda r, a: a["order"].code,
         target_id=lambda r, a: a["order"].id,
         meta=lambda r, a: {"refund_code": r.code, "amount": r.amount,
                            "refund_to": a.get("refund_to"), "reason": a.get("reason")})
def staff_cancel_order(order, actor, *, reason="", refund_to="original", notify_buyer=True):
    """Ops cancels on the buyer's behalf. Same guards as the customer cancel.
    refund_to: 'original' (queue a Mobile Money payout) or 'wallet' (store credit now)."""
    from apps.orders.models import Order, OrderEvent
    order = Order.objects.select_for_update(of=("self",)).select_related(
        "customer", "campaign").get(id=order.id)
    _check_cancellable(order)
    to_wallet = refund_to == "wallet"
    refund = queue_refund(order, actor=actor, reason=reason, notify=False, to_wallet=to_wallet)
    after_queue(refund)
    OrderEvent.objects.create(
        order=order, type="cancelled_by_staff", actor=actor,
        description=(f"Cancelled by staff; refund {refund.code} "
                     f"{'to wallet' if to_wallet else 'queued to Mobile Money'}."
                     + (f" Reason: {reason}" if reason else ""))[:1000])
    if notify_buyer:
        from apps.notifications import api as notif
        notif.notify("order_cancelled_staff", [notif.recipient(
            order.customer,
            {"order_code": order.code, "refund_code": refund.code, "amount": refund.amount,
             "refund_destination": ("has been added to your ekatostore wallet" if to_wallet
                                    else "is on its way to your Mobile Money within 5 "
                                         "working days")},
            related_order_id=order.id, related_refund_id=refund.id)])
    return refund


@transaction.atomic
@audited("campaign_failed_refunded", "campaign", ref=lambda r, a: a["campaign"].code,
         target_id=lambda r, a: a["campaign"].id,
         meta=lambda r, a: {"refunds": len(r), "failure_reason": a["campaign"].failure_reason})
def refund_failed_campaign(campaign, actor=None):
    """Auto-cancel a campaign that missed MOQ at its deadline; refund every hold."""
    from apps.campaigns.services import mark_failed
    from apps.orders.models import Order
    if campaign.status not in {CampaignStatus.LIVE, CampaignStatus.CLOSING}:
        raise ValidationError({"campaign": "Only a live/closing campaign can fail."})
    mark_failed(campaign)
    refunds = []
    for order in Order.objects.select_for_update().filter(
            campaign=campaign, escrow_state=EscrowState.HELD):
        refunds.append(queue_refund(order, actor=actor, reason="campaign_failed"))
    emit("campaign.failed", {"campaign": campaign.code, "refunds": len(refunds)})
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.campaign_failed, campaign)
    return refunds


# --------------------------------------------------------------------------
# Paying refunds out (Paystack Transfers)
# --------------------------------------------------------------------------
def process_refund(refund_id, actor):
    """queued/failed -> processing: send the money back where it came from (refund_plan);
    nothing is ever sent to a profile or login number.

    Safe with several parts: every part is recorded as a pending transfer and COMMITTED
    before any Paystack call, then sent one by one. A failed call fails only its part, so
    a retry never pays a part twice (and Paystack's unique references dedupe repeats).
    A refund held for review is only sent by a staff member (that is the approval)."""
    with transaction.atomic():
        refund = (Refund.objects.select_for_update(of=("self",))
                  .select_related("order__customer").get(id=refund_id))
        if refund.status not in {enums.RefundStatus.QUEUED, enums.RefundStatus.FAILED}:
            raise ValidationError({"refund": f"Cannot process a refund in '{refund.status}'."})
        if refund.pending_number:
            raise ValidationError({"refund": "A new payout number is waiting for Owner approval."})
        from apps.platform.services import get_setting
        if refund.attempts >= int(get_setting("refund", "payout_retry_attempts",
                                              settings.REFUND_MAX_ATTEMPTS)):
            raise ValidationError({"refund": "Maximum retry attempts reached; resolve manually."})
        if refund.held_for_review:
            if actor is None:
                raise ValidationError({"refund": "Held for review - a staff member must approve it."})
            _approve_review(refund, actor)
        parts = _record_parts(refund, actor)
    for t in parts:                                   # outside the transaction: one call per part
        _send_part(t)
    refund.refresh_from_db()
    return refund


@transaction.atomic
def complete_refund(transfer_reference):
    """transfer.success webhook -> post the cash-out and mark completed. Idempotent."""
    transfer = Transfer.objects.select_for_update().filter(reference=transfer_reference).first()
    if not transfer or transfer.status == enums.TransferStatus.SUCCESS:
        return transfer
    refund = _refund_for(transfer)
    entry = ledger.post(
        source_type=JournalSource.REFUND, source_id=refund.id if refund else transfer.id,
        description=f"Refund payout {transfer.reference}",
        legs=[
            ledger.debit(chart.REFUNDS_PAYABLE, transfer.amount,
                         refund_id=refund.id if refund else None,
                         customer_id=refund.order.customer_id if refund else None),
            ledger.credit(chart.CASH_PAYSTACK, transfer.amount,
                          refund_id=refund.id if refund else None,
                          customer_id=refund.order.customer_id if refund else None),
        ])
    transfer.status = enums.TransferStatus.SUCCESS
    transfer.journal_entry = entry
    transfer.completed_at = timezone.now()
    transfer.save(update_fields=["status", "journal_entry", "completed_at", "updated_at"])
    if refund and _all_parts_done(refund):
        refund.status = enums.RefundStatus.COMPLETED
        refund.completed_at = timezone.now()
        refund.save(update_fields=["status", "completed_at", "updated_at"])
        if refund.notify_buyer:
            emit("refund.completed", {"refund": refund.code})
        from apps.platform.services import record_audit
        record_audit("refund_completed", actor=None, target_type="refund",
                     target_ref=refund.code)
    return transfer


@transaction.atomic
def fail_refund(transfer_reference, reason=""):
    """transfer.failed webhook -> mark the refund failed for resolution."""
    transfer = Transfer.objects.select_for_update().filter(reference=transfer_reference).first()
    if not transfer:
        return None
    transfer.status = enums.TransferStatus.FAILED
    transfer.failure_reason = reason
    transfer.save(update_fields=["status", "failure_reason", "updated_at"])
    refund = _refund_for(transfer)
    if refund:
        refund.status = enums.RefundStatus.FAILED
        refund.failure_reason = reason
        refund.failure_code = failure_code_for(reason)
        refund.save(update_fields=["status", "failure_reason", "failure_code", "updated_at"])
        from apps.platform.services import record_audit
        record_audit("refund_payout_failed", actor=None, target_type="refund", target_id=refund.id,
                     target_ref=refund.code,
                     metadata={"reason": reason, "failure_code": refund.failure_code,
                               "attempts": refund.attempts, "amount": refund.amount})
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.payout_failed, refund)
        from apps.engagement import support
        staff_alerts.safe(support.on_refund_failed, refund)
        emit("refund.failed", {"refund": refund.code, "reason": reason})
    return transfer


def failure_code_for(reason):
    r = (reason or "").lower()
    if "reversed" in r:
        return "reversed"
    if "insufficient" in r or "balance" in r:
        return "insufficient_balance"
    if any(k in r for k in ("invalid", "not registered", "unregistered", "recipient",
                            "account", "number", "name mismatch")):
        return "invalid_account"
    if "limit" in r:
        return "limit_exceeded"
    if any(k in r for k in ("timeout", "timed out", "unavailable", "network", "try again")):
        return "provider_unavailable"
    return "other" if r else ""


def is_owner(staff):
    return bool(getattr(staff, "is_superuser", False)
                or (getattr(staff, "role", None) and staff.role.name == "Owner"))


@audited("refund_store_credit", "refund", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         meta=lambda r, a: {"amount": r.amount, "note": a.get("note")})
def _store_credit(refund, actor, note=""):
    """Convert a queued/failed refund to wallet credit (refunds payable -> wallet)."""
    from apps.accounts.models import Customer
    customer = Customer.objects.select_for_update().get(id=refund.order.customer_id)
    ledger.post(source_type=JournalSource.WALLET, actor=actor, source_id=refund.id,
                description=f"Refund {refund.code} -> store credit",
                legs=[ledger.debit(chart.REFUNDS_PAYABLE, refund.amount,
                                   refund_id=refund.id, customer_id=customer.id),
                      ledger.credit(chart.CUSTOMER_WALLET, refund.amount,
                                    customer_id=customer.id, refund_id=refund.id)])
    customer.wallet_balance = to_money(customer.wallet_balance + refund.amount)
    customer.save(update_fields=["wallet_balance", "updated_at"])
    refund.resolution = enums.RefundResolution.STORE_CREDIT
    refund.status = enums.RefundStatus.COMPLETED
    refund.completed_at = timezone.now()
    refund.pending_number, refund.pending_number_by = "", None
    if note:
        refund.resolution_note = note
    refund.save(update_fields=["resolution", "status", "completed_at", "pending_number",
                               "pending_number_by", "resolution_note", "updated_at"])
    emit("refund.store_credit", {"refund": refund.code, "amount": str(refund.amount)})
    return refund


def _apply_number(refund, number, actor):
    from django.core.exceptions import ValidationError as DjangoValidationError

    from apps.accounts.services import normalize_phone
    try:
        number = normalize_phone(number)
    except DjangoValidationError as exc:
        raise ValidationError({"new_number": "Enter a valid phone number."}) from exc
    # The Owner-approved number applies to THIS refund only - never saved to the profile.
    refund.payout_number = number
    refund.attempts = 0  # a fresh attempt with the approved number
    refund.pending_number, refund.pending_number_by = "", None
    refund.save(update_fields=["payout_number", "attempts", "pending_number", "pending_number_by",
                               "updated_at"])


@transaction.atomic
def resolve_refund(refund_id, resolution, actor, new_number="", note=""):
    """Owner/Finance resolution for a failed refund. A manually typed payout
    number is applied at once only when an Owner enters it; from anyone else it
    waits for Owner approval (approve_pending_number)."""
    refund = Refund.objects.select_for_update(of=("self",)).select_related("order__customer").get(id=refund_id)
    if refund.status != enums.RefundStatus.FAILED:
        raise ValidationError({"refund": "Only a failed refund can be resolved."})
    refund.resolution = resolution
    if note:
        refund.resolution_note = note
    refund.save(update_fields=["resolution", "resolution_note", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_resolve", actor=actor, target_type="refund", target_ref=refund.code,
                 metadata={"resolution": resolution, "note": note})
    if resolution == enums.RefundResolution.STORE_CREDIT:
        return _store_credit(refund, actor, note)
    if resolution == enums.RefundResolution.MANUAL_NUMBER:
        if not new_number:
            raise ValidationError({"new_number": "A new payout number is required."})
        if not is_owner(actor):
            from apps.accounts.services import normalize_phone
            try:
                refund.pending_number = normalize_phone(new_number)
            except Exception as exc:  # noqa: BLE001 - Django ValidationError
                raise ValidationError({"new_number": "Enter a valid phone number."}) from exc
            refund.pending_number_by = actor
            refund.save(update_fields=["pending_number", "pending_number_by", "updated_at"])
            return refund
        _apply_number(refund, new_number, actor)
        return process_refund(refund.id, actor)
    return process_refund(refund.id, actor)   # retry


@transaction.atomic
def approve_pending_number(refund_id, actor, *, approve=True, note=""):
    """Owner approves (payout goes out now) or rejects a typed-in number."""
    if not is_owner(actor):
        from rest_framework.exceptions import PermissionDenied
        raise PermissionDenied("Only an Owner can approve a manually entered number.")
    refund = Refund.objects.select_for_update(of=("self",)).select_related("order__customer").get(id=refund_id)
    if not refund.pending_number:
        raise ValidationError({"refund": "No payout number is waiting for approval."})
    from apps.platform.services import record_audit
    record_audit("refund_number_" + ("approved" if approve else "rejected"), actor=actor,
                 target_type="refund", target_ref=refund.code,
                 metadata={"entered_by": str(refund.pending_number_by_id), "note": note})
    if note:
        refund.resolution_note = (f"{refund.resolution_note}\n{note}".strip())
        refund.save(update_fields=["resolution_note", "updated_at"])
    if not approve:
        refund.pending_number, refund.pending_number_by = "", None
        refund.save(update_fields=["pending_number", "pending_number_by", "updated_at"])
        return refund
    _apply_number(refund, refund.pending_number, actor)
    return process_refund(refund.id, actor)


@transaction.atomic
def customer_accept_store_credit(refund_id, customer):
    """Buyer takes wallet credit instead of waiting for a payout (queued or failed)."""
    refund = (Refund.objects.select_for_update(of=("self",)).select_related("order__customer")
              .filter(id=refund_id, order__customer=customer).first())
    if refund is None:
        from rest_framework.exceptions import NotFound
        raise NotFound("No such refund.")
    if refund.status not in (enums.RefundStatus.QUEUED, enums.RefundStatus.FAILED):
        raise ValidationError({"refund": "This refund is already being paid out or is done."})
    if refund.amount <= 0:
        raise ValidationError({"refund": "Nothing to convert."})
    return _store_credit(refund, actor=None, note="Buyer chose store credit in the app.")


def refunds_summary():
    from django.db.models import Count, Min, Q, Sum
    now = timezone.now()
    today = timezone.localtime(now).date()
    qs = Refund.objects.all()
    by_status = {r["status"]: {"count": r["n"], "amount": str(to_money(r["amt"] or 0))}
                 for r in qs.values("status").annotate(n=Count("id"), amt=Sum("amount"))}
    open_q = Q(status__in=[enums.RefundStatus.QUEUED, enums.RefundStatus.PROCESSING,
                           enums.RefundStatus.FAILED])
    overdue = qs.filter(open_q, sla_due_at__lt=now).aggregate(n=Count("id"), amt=Sum("amount"))
    done = qs.filter(status=enums.RefundStatus.COMPLETED)
    d_today = done.filter(completed_at__date=today).aggregate(n=Count("id"), amt=Sum("amount"))
    d_month = done.filter(completed_at__year=today.year, completed_at__month=today.month) \
        .aggregate(n=Count("id"), amt=Sum("amount"))
    oldest = qs.filter(status=enums.RefundStatus.QUEUED).aggregate(t=Min("created_at"))["t"]
    return {
        "by_status": by_status,
        "open": {"count": qs.filter(open_q).count(),
                 "amount": str(to_money(qs.filter(open_q).aggregate(a=Sum("amount"))["a"] or 0))},
        "overdue": {"count": overdue["n"], "amount": str(to_money(overdue["amt"] or 0))},
        "escalated": qs.filter(open_q, escalated=True).count(),
        "awaiting_number_approval": qs.exclude(pending_number="").count(),
        "completed_today": {"count": d_today["n"], "amount": str(to_money(d_today["amt"] or 0))},
        "completed_this_month": {"count": d_month["n"],
                                 "amount": str(to_money(d_month["amt"] or 0))},
        "oldest_queued_at": oldest.isoformat() if oldest else None,
    }


# --------------------------------------------------------------------------
# Owner sweep (Paystack balance -> Stanbic)
# --------------------------------------------------------------------------
@transaction.atomic
def owner_sweep(amount, actor, fee="8.00"):
    from . import paystack_transfers  # noqa: F401  (real bank transfer wired at deploy)
    amount = to_money(amount)
    fee = to_money(fee)
    transfer = Transfer.objects.create(
        purpose=enums.TransferPurpose.OWNER_SWEEP, destination=enums.TransferDestination.BANK,
        amount=amount, fee=fee, idempotency_key=uuid.uuid4().hex,
        reference=f"sweep_{secrets.token_hex(6)}", initiated_by=actor,
        status=enums.TransferStatus.SUCCESS, completed_at=timezone.now())
    legs = [ledger.debit(chart.CASH_HOLDING, amount),
            ledger.credit(chart.CASH_PAYSTACK, amount)]
    if fee > 0:
        legs += [ledger.debit(chart.PROCESSING_FEES, fee),
                 ledger.credit(chart.CASH_PAYSTACK, fee)]
    entry = ledger.post(source_type=JournalSource.SETTLEMENT, actor=actor,
                        source_id=transfer.id, description="Owner sweep to holding bank",
                        legs=legs)
    transfer.journal_entry = entry
    transfer.save(update_fields=["journal_entry", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("owner_sweep", actor=actor, target_type="transfer",
                 metadata={"amount": str(amount), "fee": str(fee)})
    return transfer


# --------------------------------------------------------------------------
# SLA / batch jobs (idempotent, resumable - called by Celery beat)
# --------------------------------------------------------------------------
@audited("refund_batch_run", "refund_batch", ref=lambda r, a: str(r.id)[:8], target_id=lambda r, a: r.id,
         meta=lambda r, a: {"count": r.count, "total": r.total_amount,
                            "notify_buyers": a.get("notify_buyers")})
def run_refund_batch(actor, notify_buyers=True):
    """Process all queued refunds (daily payout window). notify_buyers=False
    suppresses the 'refund sent' message for this batch's refunds."""
    batch = RefundBatch.objects.create(created_by=actor, run_at=timezone.now())
    if not notify_buyers:
        Refund.objects.filter(status=enums.RefundStatus.QUEUED).update(notify_buyer=False)
    total, count = 0, 0
    for refund in Refund.objects.filter(status=enums.RefundStatus.QUEUED, held_for_review=False):
        try:
            process_refund(refund.id, actor)
            Refund.objects.filter(id=refund.id).update(batch=batch)
            total += float(refund.amount)
            count += 1
        except Exception:
            logger.exception("Refund %s failed in batch", refund.code)
            continue
    batch.total_amount = to_money(total)
    batch.count = count
    batch.status = "done"
    batch.save(update_fields=["total_amount", "count", "status", "updated_at"])
    return batch


def retry_failed_refunds(actor=None):
    """
    The only automatic refund retry (hourly, Celery beat "retry-failed-refunds").

    Retries a refund only when ALL of these hold:
      • it's FAILED and nobody on the team has taken it over - no resolution
        chosen and no new payout number waiting for a second approver (a retry
        then would bypass that approval);
      • it failed for a temporary reason (provider unavailable, limit) - never a
        permanent one like an unregistered number;
      • its retry time has passed and it's under the attempt limit (Ops →
        Settings → Refunds: payout_retry_hours / payout_retry_attempts).
    process_refund() locks the row and refuses anything not QUEUED/FAILED, so
    even an overlapping run can't pay the same refund twice.
    """
    from apps.engagement.support import retry_at
    now = timezone.now()
    retried = 0
    candidates = (Refund.objects.filter(status=enums.RefundStatus.FAILED, resolution="", pending_number="")
                  .select_related("transfer"))
    for refund in candidates:
        when = retry_at(refund)
        if not when or when > now:
            continue
        try:
            process_refund(refund.id, actor)
            retried += 1
        except Exception:
            logger.exception("Retry of refund %s failed", refund.code)
    return retried


def escalate_overdue_refunds():
    threshold = timezone.now() + timedelta(days=settings.REFUND_ESCALATE_DAYS_BEFORE_DUE)
    qs = Refund.objects.filter(
        status__in=[enums.RefundStatus.QUEUED, enums.RefundStatus.PROCESSING,
                    enums.RefundStatus.FAILED],
        escalated=False, sla_due_at__lte=threshold)
    rows = list(qs)
    escalated = [r.code for r in rows]
    qs.update(escalated=True)
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.refunds_overdue, rows)
    if escalated:
        emit("refund.escalated", {"refunds": escalated})
    return escalated


# ============================ Settlements & reconciliation (7b) ===========
from .models import (  # noqa: E402
    FeePosting,
    ReconciliationLine,
    ReconciliationRun,
    Settlement,
)


@transaction.atomic
@audited("fees_posted", "ledger", ref=lambda r, a: "collection fees",
         meta=lambda r, a: {"posted": r[0], "total": r[1]}, when=lambda r, a: bool(r and r[0]))
def post_collection_fees(actor=None):
    """
    Recognise Paystack per-transaction collection fees so Cash-Paystack reflects
    the true net balance. Idempotent: one FeePosting per payment (unique).
    Posts Dr Processing Fees / Cr Cash-Paystack for each unposted, succeeded
    payment that carries a gateway_fee.
    """
    from apps.orders.enums import PaymentStatus
    from apps.orders.models import Payment

    already = set(FeePosting.objects.values_list("payment_id", flat=True))
    posted, total = 0, 0.0
    qs = (Payment.objects.filter(status=PaymentStatus.SUCCEEDED, gateway_fee__gt=0)
          .exclude(id__in=already).select_related("order"))
    for p in qs:
        entry = ledger.post(
            source_type=JournalSource.SETTLEMENT, actor=actor, source_id=p.id,
            description=f"Paystack collection fee for order {p.order.code}",
            legs=[
                ledger.debit(chart.PROCESSING_FEES, p.gateway_fee,
                             order_id=p.order_id, customer_id=p.order.customer_id),
                ledger.credit(chart.CASH_PAYSTACK, p.gateway_fee,
                              order_id=p.order_id, customer_id=p.order.customer_id),
            ])
        FeePosting.objects.create(payment_id=p.id, amount=p.gateway_fee, journal_entry=entry)
        posted += 1
        total += float(p.gateway_fee)
    return posted, to_money(total)


def record_settlement(*, paystack_settlement_id, amount, fees_deducted, settled_at,
                      actor=None, destination="Paystack Balance", status="settled", note=""):
    """Idempotent audit record of a Paystack settlement/balance event (no posting)."""
    obj, _created = Settlement.objects.get_or_create(
        paystack_settlement_id=paystack_settlement_id,
        defaults={"amount": to_money(amount), "fees_deducted": to_money(fees_deducted),
                  "settled_at": settled_at, "recorded_by": actor,
                  "destination": destination, "status": status, "note": note})
    return obj


RECON_PROVIDERS = {"paystack": None, "mtn_momo": "MTN MoMo",
                   "telecel_cash": "Telecel Cash", "at_money": "AirtelTigo Money"}


@transaction.atomic
def reconcile(*, statement_lines, statement_date, actor, provider="paystack"):
    """
    Match one provider statement (one day) against our records and classify
    every line. Money-neutral: it flags, it doesn't post.

    paystack          - Paystack payments + transfers (refund payouts, sweeps).
    mtn_momo / telecel_cash / at_money - payments whose provider is that network,
                        matched on the network receipt (provider_reference) or our
                        reference.
    missing_at_provider only considers our records dated `statement_date`.
    """
    from apps.orders.enums import PaymentStatus
    from apps.orders.models import Payment

    if provider not in RECON_PROVIDERS:
        raise ValidationError({"provider": f"Use one of: {', '.join(RECON_PROVIDERS)}."})
    label = RECON_PROVIDERS[provider]
    pays = (Payment.objects.filter(status=PaymentStatus.SUCCEEDED)
            .exclude(channel="wallet").select_related("order__customer"))
    pays = pays.filter(provider=label) if label else pays.filter(is_manual=False)
    transfers = (Transfer.objects.prefetch_related("refunds__order__customer")
                 if provider == "paystack" else Transfer.objects.none())

    ours = {}   # ref -> record dict
    for p in pays:
        rec = {"amount": to_money(p.amount), "ref": p.paystack_reference or p.provider_reference,
               "phone": p.order.customer.phone, "order_id": p.order_id, "refund_id": None,
               "label": f"Payment in · {p.order.code}",
               "day": (p.paid_at or p.created_at).date(), "key": ("p", p.id)}
        for r in {p.paystack_reference, p.provider_reference} - {"", None}:
            ours[r] = rec
    for t in transfers:
        refund = next(iter(t.refunds.all()), None)
        rec = {"amount": to_money(t.amount), "ref": t.reference,
               "phone": refund.order.customer.phone if refund else "",
               "order_id": refund.order_id if refund else None,
               "refund_id": refund.id if refund else None,
               "label": (f"Refund out · {refund.code}" if refund
                         else f"{t.get_purpose_display()} · {t.reference}"),
               "day": (t.completed_at or t.created_at).date(), "key": ("t", t.id)}
        for r in {t.reference, t.paystack_transfer_code} - {"", None}:
            ours[r] = rec

    run = ReconciliationRun.objects.create(
        provider=provider, statement_date=statement_date,
        statement_lines=len(statement_lines), run_by=actor)

    seen, matched = set(), 0
    for line in statement_lines:
        ref = str(line["reference"])
        amt = to_money(line["amount"])
        rec = ours.get(ref)
        extra = {}
        if rec is None:
            result, diff, our_ref = enums.ReconResult.PROVIDER_ONLY, None, ""
        else:
            seen.add(rec["key"])
            extra = {"phone": rec["phone"] or "", "ledger_label": rec["label"][:160],
                     "order_id": rec["order_id"], "refund_id": rec["refund_id"]}
            our_ref = rec["ref"] or ref
            if rec["amount"] == amt:
                result, diff = enums.ReconResult.MATCHED, None
                matched += 1
            else:
                result, diff = enums.ReconResult.AMOUNT_MISMATCH, to_money(amt - rec["amount"])
        ReconciliationLine.objects.create(run=run, provider_ref=ref, matched_ref=our_ref,
                                          amount=amt, result=result, diff_amount=diff, **extra)

    done = set()
    for rec in ours.values():
        if rec["key"] in seen or rec["key"] in done or rec["day"] != statement_date:
            continue
        done.add(rec["key"])
        ReconciliationLine.objects.create(
            run=run, provider_ref="", matched_ref=rec["ref"] or "", amount=rec["amount"],
            result=enums.ReconResult.MISSING_AT_PROVIDER, phone=rec["phone"] or "",
            ledger_label=rec["label"][:160], order_id=rec["order_id"],
            refund_id=rec["refund_id"])
    run.matched = matched
    run.save(update_fields=["matched", "updated_at"])
    unmatched = run.lines.exclude(result=enums.ReconResult.MATCHED).count()
    if unmatched:
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.recon_unmatched, run, unmatched)
    return run


RECON_RESOLUTIONS = ("timing", "fee", "manual_payment", "duplicate", "write_off",
                     "investigating", "other")


@transaction.atomic
@audited("reconciliation_line_resolved", "reconciliation",
         ref=lambda r, a: f"{r.run.provider}:{r.run.statement_date}", target_id=lambda r, a: r.run_id,
         meta=lambda r, a: {"line": str(r.id), "resolution": r.resolution, "note": r.resolution_note,
                            "result": r.result, "amount": r.amount})
def resolve_recon_line(line_id, *, resolution, note="", actor):
    line = ReconciliationLine.objects.select_for_update(of=("self",)).select_related("run").get(id=line_id)
    if line.run.accepted_at:
        raise ValidationError({"run": "This reconciliation is already accepted."})
    if resolution not in RECON_RESOLUTIONS:
        raise ValidationError({"resolution": f"Use one of: {', '.join(RECON_RESOLUTIONS)}."})
    line.resolution, line.resolution_note = resolution, note
    line.resolved_at, line.resolved_by = timezone.now(), actor
    line.save(update_fields=["resolution", "resolution_note", "resolved_at", "resolved_by",
                             "updated_at"])
    return line


@transaction.atomic
def accept_reconciliation(run_id, actor):
    run = ReconciliationRun.objects.select_for_update().get(id=run_id)
    if run.accepted_at:
        return run
    open_lines = run.lines.exclude(result=enums.ReconResult.MATCHED).filter(resolution="")
    if open_lines.exists():
        raise ValidationError({"lines": f"{open_lines.count()} unmatched line(s) still need a "
                                        "resolution."})
    run.accepted_at, run.accepted_by = timezone.now(), actor
    run.save(update_fields=["accepted_at", "accepted_by", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("reconciliation_accepted", actor=actor, target_type="reconciliation",
                 target_ref=f"{run.provider}:{run.statement_date}", target_id=run.id)
    return run



# ============================ Refunds back to the paying method ===========
def _capacity(p):
    """What's still refundable on a Paystack payment."""
    from django.db.models import Sum
    used = (Transfer.objects.filter(source_payment=p)
            .exclude(status__in=[enums.TransferStatus.FAILED, enums.TransferStatus.REVERSED])
            .aggregate(s=Sum("amount"))["s"] or 0)
    return to_money(to_money(p.amount) - to_money(used))


def _paystack_payments(order_id):
    from apps.orders.models import Payment
    return list(Payment.objects.filter(order_id=order_id, status="succeeded",
                                       paystack_reference__startswith="eks_", is_manual=False)
                .order_by("-paid_at"))


def refund_outstanding(refund):
    """Amount not yet paid or in flight for this refund (retries never double up)."""
    from django.db.models import Sum
    done = (Transfer.objects.filter(split_refund=refund)
            .exclude(status__in=[enums.TransferStatus.FAILED, enums.TransferStatus.REVERSED])
            .aggregate(s=Sum("amount"))["s"] or 0)
    return to_money(to_money(refund.amount) - to_money(done))


def allocations(refund, amount=None):
    """[(payment, amount)] covering `amount` from the order's Paystack payments -
    the largest single payment that covers it, else split newest first. None if
    Paystack payments can't cover it (then it goes by MoMo transfer)."""
    amount = to_money(refund.amount if amount is None else amount)
    pays = [(p, _capacity(p)) for p in _paystack_payments(refund.order_id)]
    pays = [(p, cap) for p, cap in pays if cap > 0]
    single = [p for p, cap in pays if cap >= amount]
    if single:
        return [(single[0], amount)]
    if sum(cap for _, cap in pays) < amount:
        return None
    out, left = [], amount
    for p, cap in pays:
        take = min(cap, left)
        out.append((p, to_money(take)))
        left = to_money(left - take)
        if left <= 0:
            break
    return out


def source_payment(refund):
    """The main paying transaction (for display)."""
    alloc = allocations(refund)
    return alloc[0][0] if alloc else None


NEEDS_DESTINATION = "needs_destination"
ZERO = Decimal("0.00")


def _manual_momo_payments(order_id):
    """Staff-recorded payments that name the MoMo number that paid (cash has none)."""
    from apps.orders.models import Payment
    return list(Payment.objects.filter(order_id=order_id, status="succeeded", is_manual=True)
                .exclude(payer_phone="").exclude(channel="wallet").order_by("-paid_at"))


def refund_plan(refund, amount):
    """Where each part of `amount` goes - always back to where it came from, in order:
      1. Paystack payments (card / MoMo / bank) -> Refund API, back to that payment
         (one covering payment if possible, else newest first);
      2. staff-recorded MoMo payments -> that payment's paying number.
    (Any part paid from the Ekatostore wallet never reaches here: queue_refund puts it
    straight back in the wallet and the refund's amount is the cash part only.)
    Returns ([(kind, payment|None, amount, number)], leftover). A leftover (e.g. cash)
    is never guessed: the refund waits for an Owner-approved destination."""
    left = to_money(amount)
    parts = []
    pays = [(p, _capacity(p)) for p in _paystack_payments(refund.order_id)]
    pays = [(p, cap) for p, cap in pays if cap > 0]
    single = [p for p, cap in pays if cap >= left]
    if single:
        parts.append(("original", single[0], left, ""))
        left = ZERO
    else:
        for p, cap in pays:
            if left <= 0:
                break
            take = to_money(min(cap, left))
            parts.append(("original", p, take, ""))
            left = to_money(left - take)
    if left > 0:
        for p in _manual_momo_payments(refund.order_id):
            cap = _capacity(p)
            if cap <= 0:
                continue
            take = to_money(min(cap, left))
            parts.append(("momo", p, take, p.payer_phone))
            left = to_money(left - take)
            if left <= 0:
                break
    return parts, to_money(left)


def _needs_destination(refund, left, actor):
    """Part of the money has no original payment to go back to (e.g. cash). Send
    nothing; Ops resolves it (an Owner approves any number). Not auto-retried."""
    refund.status = enums.RefundStatus.FAILED
    refund.failure_code = NEEDS_DESTINATION
    refund.failure_reason = (f"GHS {left} has no original payment to return to (e.g. cash). "
                             "Choose where it goes: store credit, or a number an Owner approves.")
    refund.save(update_fields=["status", "failure_code", "failure_reason", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_needs_destination", actor=actor, target_type="refund", target_id=refund.id,
                 target_ref=refund.code, metadata={"amount": str(left)})
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.payout_failed, refund)
    return refund


def _record_parts(refund, actor):
    """Plan the refund and record each part as a PENDING transfer (inside the caller's
    transaction). Returns the transfers to send; [] when there's nothing to send."""
    outstanding = refund_outstanding(refund)
    if outstanding <= 0:
        return []
    if refund.resolution == enums.RefundResolution.MANUAL_NUMBER:
        # Owner-approved exception: that number, for this refund only. (Legacy: refunds
        # resolved before payout_number existed had the number saved on the profile.)
        from apps.accounts.payout import usable_payout_number
        number = refund.payout_number or usable_payout_number(refund.order.customer)
        parts, left = ([("momo", None, outstanding, number)], ZERO) if number else ([], outstanding)
    else:
        parts, left = refund_plan(refund, outstanding)
    if left > 0:
        _needs_destination(refund, left, actor)
        return []
    made = []
    for kind, src, amt, _number in parts:
        prefix = "rv" if kind == "original" else "rf"
        made.append(Transfer.objects.create(
            purpose=enums.TransferPurpose.REFUND, recipient_code="",
            destination=(enums.TransferDestination.ORIGINAL if kind == "original"
                         else enums.TransferDestination.MOMO),
            amount=amt, source_payment=src, split_refund=refund, idempotency_key=uuid.uuid4().hex,
            reference=f"{prefix}_{refund.code}_{secrets.token_hex(4)}", initiated_by=actor))
    refund.transfer = made[0]
    refund.status = enums.RefundStatus.PROCESSING
    refund.attempts += 1
    refund.last_attempt_at = timezone.now()
    refund.approved_by = actor
    refund.failure_code, refund.failure_reason = "", ""
    refund.save(update_fields=["transfer", "status", "attempts", "last_attempt_at", "approved_by",
                               "failure_code", "failure_reason", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_process", actor=actor, target_type="refund", target_ref=refund.code,
                 target_id=refund.id,
                 metadata={"amount": str(outstanding),
                           "parts": [{"to": k, "amount": str(a),
                                      "payment": getattr(p, "paystack_reference", None)}
                                     for k, p, a, _n in parts]})
    return made


def _part_number(t):
    """Where a MoMo part goes: the paying number of a staff-recorded payment, else the
    Owner-approved number for this refund (legacy: the profile number set back then)."""
    if t.source_payment_id and t.source_payment.payer_phone:
        return t.source_payment.payer_phone
    r = t.split_refund
    from apps.accounts.payout import usable_payout_number
    return r.payout_number or usable_payout_number(r.order.customer)


def _send_part(t):
    """One Paystack call for one recorded part. On an error the part (and the refund)
    is marked failed as temporary - the hourly retry sends what's still outstanding."""
    from . import paystack_transfers
    try:
        if t.destination == enums.TransferDestination.ORIGINAL:
            data = paystack_transfers.create_refund(transaction_reference=t.source_payment.paystack_reference,
                                                    amount_pesewas=int(to_money(t.amount) * 100))
            code = f"RFD_{data['id']}" if data.get("id") else None
            Transfer.objects.filter(id=t.id).update(paystack_transfer_code=code, updated_at=timezone.now())
        else:
            from apps.common.text import momo_provider
            number = _part_number(t)
            _key, _label, bank_code = momo_provider(number)
            customer = t.split_refund.order.customer
            recipient = paystack_transfers.create_transfer_recipient(   # per part, never cached
                name=customer.full_name or number, account_number=number, bank_code=bank_code or "MTN")
            Transfer.objects.filter(id=t.id).update(recipient_code=recipient, updated_at=timezone.now())
            data = paystack_transfers.initiate_transfer(
                recipient_code=recipient, amount_pesewas=int(to_money(t.amount) * 100),
                reason=f"ekatostore refund {t.split_refund.code}", reference=t.reference)
            Transfer.objects.filter(id=t.id).update(paystack_transfer_code=data.get("transfer_code") or None,
                                                    updated_at=timezone.now())
    except Exception as exc:   # never the message text - it could read as a permanent failure
        logger.exception("Refund part %s failed to send", t.reference)
        fail_refund(t.reference, reason=f"Paystack unavailable, will try again ({type(exc).__name__})")


# ---- fast refunds: instant when safe, else held for review -------------------
def hold_reason(refund):
    """Why this refund needs a person before it is sent ('' = send it now)."""
    from apps.platform.services import get_settings
    r = get_settings("refund")
    limit = to_money(Decimal(str(r.get("instant_limit", 2000))))
    if to_money(refund.amount) > limit:
        return f"Over the instant limit (GHS {limit:,.2f})"
    since = timezone.now() - timedelta(days=30)
    recent = Refund.objects.filter(order__customer_id=refund.order.customer_id, created_at__gte=since).count()
    if recent >= int(r.get("review_after_refunds", 3)):
        return f"{recent} refunds in the last 30 days"
    return ""


def after_queue(refund):
    """A refund just queued (customer or staff cancellation): send it within moments
    if it passes the rules, else hold it for review. Sent only after the cancellation
    commits, so a cancel that rolls back is never paid out."""
    if refund.status != enums.RefundStatus.QUEUED:
        return refund
    reason = hold_reason(refund)
    if reason:
        refund.held_for_review, refund.review_reason = True, reason[:200]
        refund.save(update_fields=["held_for_review", "review_reason", "updated_at"])
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.refund_held, refund)
        return refund
    from .tasks import process_refund_now
    transaction.on_commit(lambda: process_refund_now.delay(str(refund.id)))
    return refund


def _approve_review(refund, actor):
    refund.held_for_review = False
    refund.save(update_fields=["held_for_review", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_review_approved", actor=actor, target_type="refund", target_id=refund.id,
                 target_ref=refund.code, metadata={"amount": str(refund.amount), "reason": refund.review_reason})


def _refund_for(transfer):
    r = transfer.refunds.select_for_update().first()
    if r is None and transfer.split_refund_id:
        r = Refund.objects.select_for_update().get(id=transfer.split_refund_id)
    return r


def _all_parts_done(refund):
    """A split refund is complete when no part is in flight and nothing is left
    to pay (failed parts don't count; a retry covers them)."""
    parts = Transfer.objects.filter(split_refund=refund)
    if not parts.exists():
        return True                             # single transfer (MoMo) refund
    if parts.filter(status=enums.TransferStatus.PENDING).exists():
        return False
    return refund_outstanding(refund) <= 0


def paystack_refund_event(event, data):
    """refund.processed / refund.failed webhooks -> the matching reversal."""
    rid = data.get("id") or data.get("refund_id")
    tx_ref = data.get("transaction_reference") or (data.get("transaction") or {}).get("reference")
    t = None
    if rid:
        t = Transfer.objects.filter(paystack_transfer_code=f"RFD_{rid}").first()
    if t is None and tx_ref:
        t = (Transfer.objects.filter(source_payment__paystack_reference=tx_ref,
                                     status=enums.TransferStatus.PENDING)
             .order_by("created_at").first())
    if t is None:
        return None
    if event == "refund.processed":
        return complete_refund(t.reference)
    if event == "refund.failed":
        return fail_refund(t.reference, reason=data.get("reason") or data.get("status")
                           or "Paystack refund failed")
    return t


def refund_destination(refund):
    """What buyers and staff see: where this refund goes."""
    from apps.common.text import mask_phone, momo_provider
    if refund.resolution == "store_credit" or refund.destination_method == "wallet":
        return {"method": "wallet", "provider": "ekatostore wallet", "masked": None}
    src = (refund.transfer.source_payment if refund.transfer_id and refund.transfer.source_payment_id
           else (source_payment(refund) if refund.status in ("queued", "failed") else None))
    if src is not None:
        if src.card_last4:
            return {"method": "original", "provider": src.provider or "Card",
                    "masked": f"•• {src.card_last4}"}
        return {"method": "original", "provider": src.provider or "Mobile money",
                "masked": mask_phone(src.payer_phone) if src.payer_phone else None}
    number = refund.payout_number or refund.pending_number
    if number:
        return {"method": "momo", "provider": momo_provider(number)[1], "masked": mask_phone(number)}
    # No original payment to return it to (e.g. cash) and no approved number yet.
    return {"method": "pending", "provider": "To be confirmed by Ekatostore", "masked": None}


def check_paystack_balance():
    """Alert (once a day) when the GHS balance is below Refunds > low balance alert."""
    from django.core.cache import cache

    from apps.platform.services import get_setting

    from . import paystack_transfers
    floor = to_money(Decimal(str(get_setting("refund", "low_balance_alert", 5000))))
    try:
        balance = paystack_transfers.ghs_balance()
    except Exception:
        logger.exception("Paystack balance check failed")
        return None
    if balance is not None and balance < floor and cache.add("paystack_low_balance_alerted", 1, 86400):
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.paystack_low_balance, balance, floor)
    return balance


def check_unmatched_manual_payments(min_age_days=2, max_age_days=14):
    """Daily: staff-recorded payments (not wallet) 2-14 days old that no reconciliation
    line has matched to a real deposit - alert Finance (catches fake 'paid' orders)."""
    from django.db.models import Q, Sum

    from apps.orders.models import Payment

    from .models import ReconciliationLine
    now = timezone.now()
    pays = (Payment.objects.filter(is_manual=True, status="succeeded",
                                   created_at__lte=now - timedelta(days=min_age_days),
                                   created_at__gte=now - timedelta(days=max_age_days))
            .exclude(channel="wallet"))
    matched = set(ReconciliationLine.objects.exclude(matched_ref="").values_list("matched_ref", flat=True))
    unmatched = [p for p in pays if p.paystack_reference not in matched
                 and (not p.provider_reference or p.provider_reference not in matched)]
    if unmatched:
        from apps.notifications import staff_alerts
        total = to_money(sum((p.amount for p in unmatched), Decimal("0")))
        staff_alerts.safe(staff_alerts.manual_unmatched, len(unmatched), total)
    return [p.id for p in unmatched]


def check_refund_spike(hours=2):
    """Hourly: many customer/staff cancellations in a short window -> alert (at most every
    6 hours). Failed-campaign refunds come in bulk by design and aren't counted."""
    from django.core.cache import cache

    from apps.platform.services import get_setting
    limit = int(get_setting("refund", "spike_alert", 10))
    n = (Refund.objects.filter(created_at__gte=timezone.now() - timedelta(hours=hours))
         .exclude(order__campaign__status="failed").count())
    if n >= limit and cache.add("refund_spike_alerted", 1, 6 * 3600):
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.refund_spike, n, hours)
    return n


def record_dispute(event, data):
    """charge.dispute.create / .remind / .resolve -> PaystackDispute (+ a Finance alert)."""
    from django.utils.dateparse import parse_datetime

    from apps.orders.models import Payment

    from .models import PaystackDispute
    did = str(data.get("id") or "")
    if not did:
        return None
    tx = data.get("transaction") or {}
    pay = Payment.objects.filter(paystack_reference=tx.get("reference") or "").select_related("order").first()
    d, _ = PaystackDispute.objects.get_or_create(paystack_id=did, defaults={"payment": pay,
                                                                           "order": pay.order if pay else None})
    d.amount = to_money(Decimal(str(data.get("refund_amount") or tx.get("amount") or 0)) / 100)
    d.status = str(data.get("status") or "")[:40]
    d.category = str(data.get("category") or "")[:40]
    d.resolution = str(data.get("resolution") or "")[:60]
    d.respond_by = parse_datetime(str(data.get("dueAt") or data.get("due_at") or "")) or d.respond_by
    if event.endswith("resolve"):
        d.resolved_at = timezone.now()
    d.raw = data
    d.save()
    if not event.endswith("resolve"):
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.dispute_opened, d)
    return d


def daily_report(day):
    """One day's money: in, out, settled - and what needs a person."""
    from datetime import datetime, time

    from django.db.models import Count, Sum

    from apps.orders.models import Order, Payment

    from .models import MoneyApproval, PaystackDispute, Settlement
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    end = start + timedelta(days=1)

    def agg(qs, field="amount"):
        r = qs.aggregate(n=Count("id"), s=Sum(field))
        return {"count": r["n"] or 0, "amount": f"{to_money(r['s'] or 0):.2f}"}
    paid = Payment.objects.filter(status="succeeded", paid_at__gte=start, paid_at__lt=end)
    transfers = Transfer.objects.filter(purpose=enums.TransferPurpose.REFUND, status=enums.TransferStatus.SUCCESS,
                                        completed_at__gte=start, completed_at__lt=end)
    wallet_refunds = Refund.objects.filter(status=enums.RefundStatus.COMPLETED, completed_at__gte=start,
                                           completed_at__lt=end, resolution=enums.RefundResolution.STORE_CREDIT)
    settled = Settlement.objects.filter(settled_at__gte=start, settled_at__lt=end)
    sr = settled.aggregate(s=Sum("amount"), f=Sum("fees_deducted"), n=Count("id"))
    return {
        "date": day.isoformat(),
        "money_in": {
            "paystack": agg(paid.filter(is_manual=False).exclude(paystack_reference__startswith="wallet_")),
            "manual": agg(paid.filter(is_manual=True).exclude(channel="wallet")),
            "wallet_used": agg(Order.objects.filter(created_at__gte=start, created_at__lt=end, wallet_applied__gt=0),
                               "wallet_applied"),
        },
        "money_out": {"refunds_to_source": agg(transfers), "refunds_to_wallet": agg(wallet_refunds)},
        "settled_to_bank": {"count": sr["n"] or 0, "amount": f"{to_money(sr['s'] or 0):.2f}",
                            "fees": f"{to_money(sr['f'] or 0):.2f}"},
        "needs_attention": {
            "refunds_failed": Refund.objects.filter(status=enums.RefundStatus.FAILED).count(),
            "refunds_held_for_review": Refund.objects.filter(status=enums.RefundStatus.QUEUED, held_for_review=True).count(),
            "approvals_pending": MoneyApproval.objects.filter(status="pending").count(),
            "manual_unmatched": len(_unmatched_manual_ids()),
            "disputes_open": PaystackDispute.objects.filter(resolved_at__isnull=True).count(),
        },
    }


def _unmatched_manual_ids(min_age_days=2, max_age_days=14):
    from apps.orders.models import Payment

    from .models import ReconciliationLine
    now = timezone.now()
    pays = (Payment.objects.filter(is_manual=True, status="succeeded",
                                   created_at__lte=now - timedelta(days=min_age_days),
                                   created_at__gte=now - timedelta(days=max_age_days)).exclude(channel="wallet"))
    matched = set(ReconciliationLine.objects.exclude(matched_ref="").values_list("matched_ref", flat=True))
    return [p.id for p in pays if p.paystack_reference not in matched
            and (not p.provider_reference or p.provider_reference not in matched)]


PAYSTACK_DONE = {"processed", "success"}
PAYSTACK_FAILED = {"failed", "reversed", "abandoned"}


def check_refund_with_paystack(refund_id):
    """A refund stays "processing" until Paystack's webhook confirms each part. If that
    webhook was missed, ask Paystack directly and apply the answer through the SAME paths
    the webhooks use (complete_refund / fail_refund / paystack_refund_event), so the ledger
    is identical. -> {"status": <refund status after>, "parts": [{part, paystack}]}."""
    from . import paystack_transfers
    refund = Refund.objects.get(id=refund_id)
    out = []
    if refund.status != enums.RefundStatus.PROCESSING:
        return {"status": refund.status, "parts": out}
    for t in Transfer.objects.filter(split_refund=refund, status=enums.TransferStatus.PENDING).order_by("created_at"):
        try:
            if t.destination == enums.TransferDestination.ORIGINAL:
                code = (t.paystack_transfer_code or "").removeprefix("RFD_")
                if not code:
                    out.append({"part": t.reference, "paystack": "not sent yet"})
                    continue
                st = str(paystack_transfers.fetch_refund(code).get("status") or "").lower()
                with transaction.atomic():
                    if st in PAYSTACK_DONE:
                        paystack_refund_event("refund.processed", {"id": code})
                    elif st in PAYSTACK_FAILED:
                        paystack_refund_event("refund.failed", {"id": code, "reason": f"Paystack: {st}"})
            else:
                st = str(paystack_transfers.verify_transfer(t.reference).get("status") or "").lower()
                with transaction.atomic():
                    if st in PAYSTACK_DONE:
                        complete_refund(t.reference)
                    elif st in PAYSTACK_FAILED:
                        fail_refund(t.reference, reason=f"Paystack transfer {st}")
            out.append({"part": t.reference, "paystack": st or "unknown"})
        except Exception as exc:  # noqa: BLE001 - one part's error mustn't stop the others
            logger.warning("Paystack status check failed for %s: %s", t.reference, exc)
            out.append({"part": t.reference, "paystack": "couldn't check", "error": type(exc).__name__})
    refund.refresh_from_db()
    return {"status": refund.status, "parts": out}


def check_processing_refunds(older_than_minutes=60, limit=50):
    """Hourly: refunds still "processing" an hour after sending (a missed webhook) are
    checked with Paystack. Returns how many changed."""
    cutoff = timezone.now() - timedelta(minutes=older_than_minutes)
    changed = 0
    for rid in (Refund.objects.filter(status=enums.RefundStatus.PROCESSING, updated_at__lt=cutoff)
                .order_by("updated_at").values_list("id", flat=True)[:limit]):
        if check_refund_with_paystack(rid)["status"] != enums.RefundStatus.PROCESSING:
            changed += 1
    return changed

