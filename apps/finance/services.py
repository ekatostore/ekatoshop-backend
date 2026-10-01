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
def cancel_order(order, customer, reason=""):
    """Customer cancellation - free while the campaign is still short of MOQ.
    Ownership is enforced by the view (someone else's order is a 404)."""
    _check_cancellable(order)
    refund = queue_refund(order, actor=None, reason=reason)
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
@transaction.atomic
def process_refund(refund_id, actor):
    """queued -> processing: create a Paystack transfer to the buyer's MoMo."""
    from . import paystack_transfers
    refund = Refund.objects.select_for_update(of=("self",)).select_related("order__customer").get(id=refund_id)
    if refund.status not in {enums.RefundStatus.QUEUED, enums.RefundStatus.FAILED}:
        raise ValidationError({"refund": f"Cannot process a refund in '{refund.status}'."})
    if refund.pending_number:
        raise ValidationError({"refund": "A new payout number is waiting for Owner approval."})
    from apps.platform.services import get_setting
    if refund.attempts >= int(get_setting("refund", "payout_retry_attempts",
                                          settings.REFUND_MAX_ATTEMPTS)):
        raise ValidationError({"refund": "Maximum retry attempts reached; resolve manually."})

    reversed_ = _reverse_to_source(refund, actor)
    if reversed_ is not None:
        return reversed_
    customer = refund.order.customer
    recipient = customer.paystack_recipient_code
    if not recipient:
        from apps.common.text import momo_provider
        number = customer.momo_payout_number or customer.phone
        _key, _label, bank_code = momo_provider(number)
        recipient = paystack_transfers.create_transfer_recipient(
            name=customer.full_name or customer.phone,
            account_number=number, bank_code=bank_code or "MTN")
        customer.paystack_recipient_code = recipient
        customer.save(update_fields=["paystack_recipient_code", "updated_at"])

    transfer = Transfer.objects.create(
        purpose=enums.TransferPurpose.REFUND, recipient_code=recipient,
        destination=enums.TransferDestination.MOMO, amount=refund.amount,
        idempotency_key=uuid.uuid4().hex, reference=f"rf_{refund.code}_{secrets.token_hex(4)}",
        initiated_by=actor)
    data = paystack_transfers.initiate_transfer(
        recipient_code=recipient, amount_pesewas=int(to_money(refund.amount) * 100),
        reason=f"ekatostore refund {refund.code}", reference=transfer.reference)
    transfer.paystack_transfer_code = data.get("transfer_code", "")
    transfer.save(update_fields=["paystack_transfer_code", "updated_at"])

    refund.transfer = transfer
    refund.status = enums.RefundStatus.PROCESSING
    refund.attempts += 1
    refund.last_attempt_at = timezone.now()
    refund.approved_by = actor
    refund.save(update_fields=["transfer", "status", "attempts", "last_attempt_at",
                               "approved_by", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_process", actor=actor, target_type="refund",
                 target_ref=refund.code, metadata={"amount": str(refund.amount)})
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
    customer = refund.order.customer
    customer.momo_payout_number = number
    customer.paystack_recipient_code = ""  # force a new recipient
    customer.save(update_fields=["momo_payout_number", "paystack_recipient_code", "updated_at"])
    refund.attempts = 0  # a fresh attempt with the corrected number
    refund.pending_number, refund.pending_number_by = "", None
    refund.save(update_fields=["attempts", "pending_number", "pending_number_by", "updated_at"])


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
    for refund in Refund.objects.filter(status=enums.RefundStatus.QUEUED):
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


def _reverse_to_source(refund, actor):
    from . import paystack_transfers
    if refund.resolution == "manual_number":   # staff override: pay that MoMo number
        return None
    outstanding = refund_outstanding(refund)
    if outstanding <= 0:
        return refund
    alloc = allocations(refund, outstanding)
    if alloc is None:
        return None
    first = None
    for src, amt in alloc:
        t = Transfer.objects.create(
            purpose=enums.TransferPurpose.REFUND, recipient_code="",
            destination=enums.TransferDestination.ORIGINAL, amount=amt, source_payment=src,
            split_refund=refund, idempotency_key=uuid.uuid4().hex,
            reference=f"rv_{refund.code}_{secrets.token_hex(4)}", initiated_by=actor)
        data = paystack_transfers.create_refund(transaction_reference=src.paystack_reference,
                                                amount_pesewas=int(amt * 100))
        t.paystack_transfer_code = f"RFD_{data.get('id', '')}"
        t.save(update_fields=["paystack_transfer_code", "updated_at"])
        first = first or t
    refund.transfer = first
    refund.status = enums.RefundStatus.PROCESSING
    refund.attempts += 1
    refund.last_attempt_at = timezone.now()
    refund.approved_by = actor
    refund.save(update_fields=["transfer", "status", "attempts", "last_attempt_at",
                               "approved_by", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("refund_process", actor=actor, target_type="refund", target_ref=refund.code,
                 target_id=refund.id,
                 metadata={"amount": str(outstanding), "via": "paystack_refund",
                           "parts": [{"payment": p.paystack_reference, "amount": str(a)}
                                     for p, a in alloc]})
    return refund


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
    c = refund.order.customer
    number = refund.pending_number or c.momo_payout_number or c.phone
    return {"method": "momo", "provider": momo_provider(number)[1], "masked": mask_phone(number)}
