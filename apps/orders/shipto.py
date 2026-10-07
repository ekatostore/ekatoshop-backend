"""
Change an order's delivery address until the last-mile handover (A11).

  cheaper / same fee -> applied now; any difference credited to the wallet
  pricier            -> wallet credit first; if that covers it, applied now;
                        otherwise held as a pending change (30 min) until the
                        difference is paid: POST shop/orders/{id}/pay/
                        {purpose: "delivery", method, …}
"""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.response import Response

from apps.common.errors import api_error
from apps.common.money import to_money
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource

PENDING_TTL = timedelta(minutes=30)


def _fee_account(order):
    """Held orders keep delivery money in escrow; after release it's income."""
    return chart.CUSTOMER_ESCROW if order.escrow_state == "held" else chart.DELIVERY_INCOME


def _snapshot(addr):
    return addr.as_ship_to() | {"recipient_name": addr.recipient_name, "notes": addr.notes}


def _clear_pending(order):
    order.pending_ship_to = {}
    order.pending_delivery_fee = None
    order.pending_wallet_part = Decimal("0.00")
    order.pending_ship_to_expires_at = None


def _pending_fields():
    return ["pending_ship_to", "pending_delivery_fee", "pending_wallet_part",
            "pending_ship_to_expires_at"]


def _serialize(order, **extra):
    from .serializers import CustomerOrderSerializer
    return Response({"order": CustomerOrderSerializer(order).data, **extra})


def change_ship_to(order, customer, address_id, use_wallet=True):
    from apps.engagement.models import CustomerAddress
    from apps.fulfillment.models import LastMileBooking

    from .pricing import delivery_fee
    from .services import _log
    if not address_id:
        return Response({"address_id": ["Choose a saved address."]}, status=400)
    order.refresh_from_db()                 # decide on current state, not the caller's copy
    addr = get_object_or_404(CustomerAddress, id=address_id, customer=customer)
    if order.status in ("delivered", "cancelled"):
        return api_error("already_dispatched", "This order can no longer be changed.", 409)
    stage = order.shipment.current_stage if order.shipment_id else ""
    if stage in ("out_for_delivery", "delivered") or \
            LastMileBooking.objects.filter(order=order).exists():
        return api_error("already_dispatched",
                         "It's already with the delivery driver - contact support.", 409)
    if order.escrow_state not in ("held", "released"):
        return api_error("not_paid", "Pay for the order first.", 409)
    new_fee = delivery_fee(subtotal=to_money(order.unit_price_locked * order.quantity),
                           address=addr, campaign=order.campaign, quantity=order.quantity)
    diff = to_money(new_fee - order.delivery_fee)
    where = addr.area or addr.city or addr.line1
    with transaction.atomic():
        order = type(order).objects.select_for_update().get(pk=order.pk)
        customer = type(customer).objects.select_for_update().get(pk=customer.pk)
        if diff <= 0:                                    # cheaper or same
            credit = -diff
            order.ship_to_snapshot = _snapshot(addr)
            _clear_pending(order)
            fields = ["ship_to_snapshot", *_pending_fields(), "updated_at"]
            if credit > 0:
                order.delivery_fee = new_fee
                order.total_amount = to_money(order.total_amount - credit)
                fields += ["delivery_fee", "total_amount"]
                ledger.post(source_type=JournalSource.WALLET, source_id=order.id,
                            description=f"Delivery fee reduced on {order.code}", legs=[
                                ledger.debit(_fee_account(order), credit, order_id=order.id,
                                             customer_id=customer.id),
                                ledger.credit(chart.CUSTOMER_WALLET, credit, order_id=order.id,
                                              customer_id=customer.id)])
                customer.wallet_balance = to_money(customer.wallet_balance + credit)
                customer.save(update_fields=["wallet_balance", "updated_at"])
            order.save(update_fields=fields)
            _log(order, "ship_to_changed", f"Delivery address changed to {where}"
                 f"{f'; GHS {credit:,.2f} credited to wallet' if credit > 0 else ''}.")
            return _serialize(order, wallet_credited=str(credit), wallet_used="0.00")

        wallet_part = to_money(min(customer.wallet_balance, diff)) if use_wallet else \
            Decimal("0.00")
        if wallet_part >= diff:                          # wallet covers it: apply now
            _apply(order, customer, _snapshot(addr), new_fee, diff, wallet_part=diff,
                   cash=Decimal("0.00"), note=f"Delivery address changed to {where}; "
                                              f"GHS {diff:,.2f} paid from wallet.")
            return _serialize(order, wallet_credited="0.00", wallet_used=str(diff))
        order.pending_ship_to = _snapshot(addr)
        order.pending_delivery_fee = new_fee
        order.pending_wallet_part = wallet_part
        order.pending_ship_to_expires_at = timezone.now() + PENDING_TTL
        order.save(update_fields=[*_pending_fields(), "updated_at"])
    due = to_money(diff - wallet_part)
    return api_error("fee_difference",
                     f"Delivering to {where} costs GHS {diff:,.2f} more. Pay "
                     f"GHS {due:,.2f} to confirm the new address.", 402,
                     amount=str(diff), wallet_applied=str(wallet_part), amount_due=str(due),
                     new_delivery_fee=str(new_fee),
                     pending_expires_at=order.pending_ship_to_expires_at.isoformat(),
                     pay_with={"endpoint": f"shop/orders/{order.id}/pay/",
                               "body": {"purpose": "delivery"}})


def pending_valid(order):
    return bool(order.pending_ship_to and order.pending_delivery_fee is not None and
                order.pending_ship_to_expires_at and
                order.pending_ship_to_expires_at > timezone.now())


def start_delivery_topup(order, d, *, view):
    """POST shop/orders/{id}/pay/ {purpose: delivery, method, …}"""
    from . import enums
    from . import payments as pay_flow
    from .models import Payment
    if not pending_valid(order):
        return api_error("no_pending_change", "There's no address change waiting for payment, "
                         "or it expired. Choose the address again.", 409)
    diff = to_money(order.pending_delivery_fee - order.delivery_fee)
    due = to_money(diff - order.pending_wallet_part)
    import secrets
    import uuid
    payment = Payment.objects.create(
        order=order, channel=enums.PaymentChannel.MOBILE_MONEY, amount=due, purpose="delivery",
        idempotency_key=uuid.uuid4().hex, paystack_reference=f"eks_{secrets.token_hex(12)}")
    payment = pay_flow.start_attempt(order, method=d["method"], phone=d.get("phone") or None,
                                     provider=d.get("provider"),
                                     saved_card_id=d.get("authorization_id"), payment=payment)
    return Response(view._payload(order, payment))


def _apply(order, customer, snapshot, new_fee, diff, *, wallet_part, cash, note, payment=None):
    """Move the fee difference in (cash and/or wallet) and switch the address."""
    from .services import _log
    target = _fee_account(order)
    legs = []
    if cash > 0:
        legs.append(ledger.debit(chart.CASH_PAYSTACK, cash, order_id=order.id,
                                 customer_id=customer.id))
    if wallet_part > 0:
        legs.append(ledger.debit(chart.CUSTOMER_WALLET, wallet_part, order_id=order.id,
                                 customer_id=customer.id))
        customer.wallet_balance = to_money(customer.wallet_balance - wallet_part)
        customer.save(update_fields=["wallet_balance", "updated_at"])
    legs.append(ledger.credit(target, to_money(cash + wallet_part), order_id=order.id,
                              customer_id=customer.id))
    ledger.post(source_type=JournalSource.PAYMENT if payment else JournalSource.WALLET,
                source_id=payment.id if payment else order.id,
                description=f"Delivery fee difference on {order.code}", legs=legs)
    order.ship_to_snapshot = snapshot
    order.delivery_fee = new_fee
    order.total_amount = to_money(order.total_amount + diff)
    # wallet money stays wallet money: a later cancel returns it to the wallet
    order.wallet_applied = to_money((order.wallet_applied or 0) + wallet_part)
    _clear_pending(order)
    order.save(update_fields=["ship_to_snapshot", "delivery_fee", "total_amount",
                              "wallet_applied", *_pending_fields(), "updated_at"])
    _log(order, "ship_to_changed", note)


def apply_delivery_topup(payment, order, *, gateway_fee=None, provider="",
                         provider_reference=""):
    """confirm_payment() for purpose=delivery. Applies the pending address; if the
    change expired or was replaced, the money is refunded instead."""
    from . import enums
    from .services import _refund_duplicate_payment
    if payment.status == enums.PaymentStatus.SUCCEEDED:
        return payment
    order = type(order).objects.select_for_update().get(pk=order.pk)
    expected = (to_money(order.pending_delivery_fee - order.delivery_fee
                         - order.pending_wallet_part)
                if order.pending_delivery_fee is not None else None)
    if not order.pending_ship_to or expected is None or expected != to_money(payment.amount) \
            or order.status in ("cancelled", "delivered"):
        _refund_duplicate_payment(payment, order, gateway_fee=gateway_fee, provider=provider,
                                  provider_reference=provider_reference)
        return payment
    payment.status = enums.PaymentStatus.SUCCEEDED
    payment.paid_at = timezone.now()
    payment.gateway_fee = gateway_fee
    payment.provider = provider or payment.provider
    payment.provider_reference = provider_reference or payment.provider_reference
    payment.save(update_fields=["status", "paid_at", "gateway_fee", "provider",
                                "provider_reference", "updated_at"])
    customer = type(order.customer).objects.select_for_update().get(pk=order.customer_id)
    wallet_part = to_money(min(order.pending_wallet_part, customer.wallet_balance))
    diff = to_money(order.pending_delivery_fee - order.delivery_fee)
    where = order.pending_ship_to.get("area") or order.pending_ship_to.get("city") or "the new address"
    _apply(order, customer, order.pending_ship_to, order.pending_delivery_fee,
           to_money(payment.amount + wallet_part), wallet_part=wallet_part,
           cash=to_money(payment.amount), payment=payment,
           note=f"Delivery address changed to {where}; GHS {diff:,.2f} fee difference paid.")
    return payment
