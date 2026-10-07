"""
Order / payment / escrow services.

The two critical pieces:
  * checkout(): validates joinability + per-buyer cap, snapshots the tier price,
    creates the order + a pending payment, initialises Paystack.
  * confirm_payment(): the idempotent, race-safe heart. Under row locks on the
    payment, order and campaign, it marks the payment succeeded exactly once,
    posts the escrow entry into the double-entry ledger, increments
    committed_units, locks tiers on the first paid order, and transitions the
    campaign to target_met when MOQ is crossed. Safe under concurrent webhooks.
"""
import secrets
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import Customer
from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign, CampaignTier
from apps.campaigns.services import transition as campaign_transition
from apps.common.money import to_money
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource

from . import enums
from .models import Order, OrderEvent, OrderItem, Payment

JOINABLE = {CampaignStatus.LIVE, CampaignStatus.CLOSING}


from apps.platform.audit import audited  # noqa: E402


def _generate_order_code():
    return f"KG-{10001 + Order.objects.count()}"


def _log(order, type_, description="", actor=None):
    OrderEvent.objects.create(order=order, type=type_, description=description, actor=actor)


def can_join(campaign) -> bool:
    # Selling stops at the deadline, even while a missed campaign waits in
    # `closing` for Finance to confirm the failure.
    if campaign.closed_at or (campaign.deadline and campaign.deadline <= timezone.now()):
        return False
    if campaign.status in JOINABLE:
        return True
    return (campaign.status == CampaignStatus.TARGET_MET
            and campaign.keep_selling_after_moq)


def _vat_included(total):
    rate = Decimal(str(settings.VAT_RATE_PERCENT))
    return to_money(total * rate / (Decimal("100") + rate))


@transaction.atomic
def checkout(*, customer, campaign_id, tier_id=None, quantity, delivery_fee=None,
             ship_to=None, channel=enums.PaymentChannel.MOBILE_MONEY, use_wallet=False,
             address=None,
             client_request_key="", create_payment=True, placed_via="customer", source="",
             device=""):
    """create_payment=False (staff-recorded MoMo/cash) returns (order, None); the
    caller records the payment."""
    if quantity < 1:
        raise ValidationError({"quantity": "Quantity must be at least 1."})

    campaign = Campaign.objects.select_for_update().get(id=campaign_id)
    if not can_join(campaign):
        raise ValidationError({"campaign": "This campaign is not open for new orders."})

    # Tiers are campaign-wide bands: the server picks the band containing the
    # committed units now. A tier_id from the client is only a check.
    from .pricing import PRICE_HOLD, TierChanged, band_tier
    tier = band_tier(campaign)
    if tier is None:
        raise ValidationError({"tier": "This campaign has no active price tier."})
    if tier_id and str(tier_id) != str(tier.id):
        raise TierChanged(tier)


    if campaign.per_buyer_cap:
        existing = (Order.objects
                    .filter(customer=customer, campaign=campaign)
                    .exclude(status=enums.OrderStatus.CANCELLED)
                    .aggregate(q=Sum("quantity"))["q"] or 0)
        if existing + quantity > campaign.per_buyer_cap:
            raise ValidationError(
                {"quantity": f"Exceeds the per-buyer cap of {campaign.per_buyer_cap}."})

    unit_price = tier.unit_price_ghs
    if (ship_to or {}).get("pickup"):
        from .delivery import pickup_ship_to
        who = {k: (ship_to or {}).get(k, "") for k in ("recipient_name", "phone")}
        address, ship_to = None, {**pickup_ship_to(), **who}   # collect from the warehouse: free
    if address is not None and not ship_to:
        ship_to = address.as_ship_to()
    if delivery_fee is None:        # customers never set the fee; staff flows may
        known = address is not None or bool((ship_to or {}).get("region"))
        if known:
            from .delivery import quote_delivery
            dq = quote_delivery(campaign=campaign, quantity=quantity, subtotal=to_money(unit_price * quantity),
                                address=address, ship_to=ship_to)
            if not dq["available"]:
                raise ValidationError({"delivery": dq["reason"]})
            delivery_fee = Decimal(dq["fee"])
        else:
            delivery_fee = Decimal("0")
    delivery_fee = to_money(delivery_fee)
    total = to_money(unit_price * quantity + delivery_fee)

    # Optionally redeem wallet credit. Reserve it now under a customer lock
    # (race-safe); the ledger Dr Wallet is posted at confirm.
    applied = Decimal("0")
    if use_wallet:
        locked = Customer.objects.select_for_update().get(id=customer.id)
        if locked.payouts_frozen:
            raise ValidationError({"use_wallet": "Your account is locked for your safety. Contact support to unlock it."})
        applied = min(locked.wallet_balance, total)
        if applied > 0:
            locked.wallet_balance = to_money(locked.wallet_balance - applied)
            locked.save(update_fields=["wallet_balance", "updated_at"])
    remaining = to_money(total - applied)

    order = Order.objects.create(
        code=_generate_order_code(), customer=customer, campaign=campaign,
        chosen_tier=tier, quantity=quantity, unit_price_locked=unit_price,
        delivery_fee=delivery_fee, vat_amount=_vat_included(total),
        wallet_applied=applied, total_amount=total, ship_to_snapshot=ship_to or {},
        client_request_key=client_request_key, placed_via=placed_via,
        source=(source or "")[:16], device=(device or "")[:10],
        price_held_until=timezone.now() + PRICE_HOLD)
    OrderItem.objects.create(order=order, product=campaign.product,
                             quantity=quantity, unit_price=unit_price)
    _log(order, "created", f"Joined {campaign.code} x{quantity} at tier {tier.label}")
    if placed_via == "customer":   # server-side "Reached checkout" for the conversion report
        from apps.engagement.models import FunnelEvent
        FunnelEvent.objects.create(event="checkout_reached", campaign=campaign,
                                   visitor_key=str(customer.id), customer=customer,
                                   channel=(source or "")[:16], device=(device or "")[:10])

    if not create_payment and remaining > 0:
        return order, None
    if remaining <= 0:  # fully covered by wallet -> confirm immediately, no Paystack
        payment = Payment.objects.create(
            order=order, channel=enums.PaymentChannel.WALLET, amount=Decimal("0"),
            is_manual=True, idempotency_key=uuid.uuid4().hex, provider="ekatostore wallet",
            paystack_reference=f"wallet_{secrets.token_hex(10)}")
        confirm_payment(payment.id)
        payment.refresh_from_db()
    else:
        payment = Payment.objects.create(
            order=order, channel=channel, amount=remaining,
            idempotency_key=uuid.uuid4().hex,
            paystack_reference=f"eks_{secrets.token_hex(12)}")
    return order, payment


def init_paystack(payment, email):
    """Initialise the Paystack transaction for a pending payment."""
    from . import paystack
    data = paystack.initialize_transaction(
        email=email or "buyer@ekatostore.com",
        amount_pesewas=int(to_money(payment.amount) * 100),
        reference=payment.paystack_reference,
        channel=payment.channel if payment.channel != enums.PaymentChannel.CARD_HOSTED else None,
        metadata={"order_id": str(payment.order_id)})
    payment.paystack_access_code = data.get("access_code", "")
    payment.save(update_fields=["paystack_access_code", "updated_at"])
    return data


@transaction.atomic
def confirm_payment(payment_id, *, gateway_fee=None, authorization_code="", actor=None,
                    provider="", provider_reference="", card_last4=""):
    """Idempotent + race-safe. Returns (payment, already_confirmed: bool)."""
    payment = Payment.objects.select_for_update(of=("self",)).select_related("order").get(id=payment_id)
    if payment.status == enums.PaymentStatus.SUCCEEDED:
        return payment, True                      # idempotent no-op

    order = Order.objects.select_for_update().get(id=payment.order_id)
    if order.status == enums.OrderStatus.CANCELLED:
        raise ValidationError({"order": "Cannot confirm payment on a cancelled order."})

    campaign = Campaign.objects.select_for_update().get(id=order.campaign_id)

    if payment.purpose == "delivery":
        from .shipto import apply_delivery_topup
        return apply_delivery_topup(payment, order, gateway_fee=gateway_fee, provider=provider,
                                    provider_reference=provider_reference), False

    if payment.purpose == "order" and not payment.quantity_delta and \
            order.escrow_state in (enums.EscrowState.HELD, enums.EscrowState.RELEASED):
        _refund_duplicate_payment(payment, order, gateway_fee=gateway_fee,
                                  provider=provider, provider_reference=provider_reference)
        return payment, True

    # 1) mark payment succeeded (once)
    payment.status = enums.PaymentStatus.SUCCEEDED
    payment.paid_at = timezone.now()
    if gateway_fee is not None:
        payment.gateway_fee = to_money(gateway_fee)
    if authorization_code:
        payment.authorization_code = authorization_code
    if provider:
        payment.provider = provider
    if provider_reference:
        payment.provider_reference = provider_reference
    if card_last4:
        payment.card_last4 = card_last4
    payment.save(update_fields=["status", "paid_at", "gateway_fee", "authorization_code",
                                "provider", "provider_reference", "card_last4",
                                "updated_at"])

    if payment.quantity_delta:
        _confirm_top_up(payment, order, campaign, actor=actor)
        return payment, False

    # 2) escrow posting: hold the buyer's money (liability), gross of fees
    escrow_legs = []
    if payment.amount > 0:
        escrow_legs.append(ledger.debit(chart.CASH_PAYSTACK, payment.amount,
                           order_id=order.id, customer_id=order.customer_id))
    if order.wallet_applied and order.wallet_applied > 0:
        escrow_legs.append(ledger.debit(chart.CUSTOMER_WALLET, order.wallet_applied,
                           order_id=order.id, customer_id=order.customer_id))
    escrow_legs.append(ledger.credit(chart.CUSTOMER_ESCROW, order.total_amount,
                       order_id=order.id, customer_id=order.customer_id))
    ledger.post(source_type=JournalSource.PAYMENT,
                description=f"Escrow hold for order {order.code}",
                source_id=payment.id, actor=actor, legs=escrow_legs)
    order.escrow_state = enums.EscrowState.HELD
    order.save(update_fields=["escrow_state", "updated_at"])
    _log(order, "payment_held", f"Payment received; {order.total_amount} held in escrow.")

    # 3) race-safe counter + tier lock + MOQ crossing (campaign row is locked)
    before = campaign.committed_units
    campaign.committed_units = before + order.quantity
    fields = ["committed_units", "updated_at"]
    if not campaign.tiers_locked:
        campaign.tiers_locked = True
        fields.append("tiers_locked")
    crossed = (before < campaign.moq_target <= campaign.committed_units
               and campaign.status in JOINABLE)
    if crossed:
        campaign_transition(campaign, CampaignStatus.TARGET_MET)
        from apps.campaigns.hooks import on_target_met
        on_target_met(campaign, via="payment")
        fields.append("status")
    campaign.save(update_fields=fields)
    if crossed:
        _log(order, "moq_reached",
             f"Campaign {campaign.code} reached MOQ "
             f"({campaign.committed_units}/{campaign.moq_target}).")
    from apps.engagement.saved_alerts import after_units_change
    after_units_change(campaign, before)              # "price drop" to people who saved it

    # Risk check (high value + new account + new address -> held for a quick call). Best-effort.
    try:
        with transaction.atomic():
            from .risk import check as risk_check
            risk_check(order)
    except Exception:
        import logging
        logging.getLogger("ekatostore.orders").exception("risk check failed")

    # Referral credit is best-effort: a hiccup must never roll back the payment.
    try:
        with transaction.atomic():
            from apps.engagement.services import grant_referral_on_first_order
            grant_referral_on_first_order(order.customer, actor=actor)
    except Exception:
        import logging
        logging.getLogger("ekatostore.orders").exception("referral grant failed")

    return payment, False


@transaction.atomic
@audited("manual_payment_recorded", "order", ref=lambda r, a: a["order"].code,
         target_id=lambda r, a: a["order"].id,
         meta=lambda r, a: {"amount": r.amount, "channel": r.channel, "provider": r.provider,
                            "reference": r.provider_reference or r.paystack_reference})
def record_manual_payment(order, actor, channel=enums.PaymentChannel.MOBILE_MONEY,
                          reference="", amount=None, paid_at=None, note="", provider="", payer_phone=""):
    """Staff records a payment collected off-platform (WhatsApp / walk-in)."""
    payment = Payment.objects.create(
        order=order, channel=channel, amount=(amount or order.total_amount),
        is_manual=True, collected_by=actor, idempotency_key=uuid.uuid4().hex,
        paid_at=paid_at or timezone.now(),
        paystack_reference=(reference or f"manual_{secrets.token_hex(8)}"),
        provider=provider or CHANNEL_PROVIDER_LABEL.get(channel, ""),
        provider_reference=reference or "",
        payer_phone=payer_phone or "")          # MoMo: where a refund goes back to
    confirm_payment(payment.id, actor=actor)
    payment.refresh_from_db()   # reflect the confirmed status
    if note:
        _log(order, "manual_payment", note, actor=actor)
    return payment


@transaction.atomic
@audited("order_held", "order", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         meta=lambda r, a: {"reason": a.get("reason"), "reason_code": a.get("reason_code"),
                            "note": a.get("note")}, when=lambda r, a: a["held"])
@audited("order_released", "order", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         when=lambda r, a: not a["held"])
def set_hold(order, *, held, reason="", actor=None, reason_code="", note="",
             notify_buyer=False):
    """Hold / release an order. `reason` is buyer-facing (used in the on_hold
    message); `note` is staff-only and goes on the timeline only."""
    order.is_held = held
    order.hold_reason = reason if held else ""
    order.hold_reason_code = reason_code if held else ""
    order.save(update_fields=["is_held", "hold_reason", "hold_reason_code", "updated_at"])
    parts = [p for p in (reason_code, reason) if p]
    description = " · ".join(parts)
    if note:
        description = f"{description} - Note: {note}" if description else f"Note: {note}"
    _log(order, "held" if held else "unheld", description, actor=actor)
    if held and notify_buyer:
        from apps.notifications import api as notif
        notif.notify("on_hold", [notif.recipient(
            order.customer, {"order_code": order.code,
                             "reason": reason or "we're checking a detail on it"},
            related_order_id=order.id)])
    return order


# --------------------------------------------------------------------------
# Payment provider details (what the buyer paid with)
# --------------------------------------------------------------------------
CHANNEL_PROVIDER_LABEL = {
    enums.PaymentChannel.MOBILE_MONEY: "Mobile Money",
    enums.PaymentChannel.BANK: "Bank transfer",
    enums.PaymentChannel.CARD_HOSTED: "Card",
    enums.PaymentChannel.WALLET: "ekatostore wallet",
}
_MOMO_LABEL = {"mtn": "MTN MoMo", "vod": "Telecel Cash", "tgo": "AirtelTigo Money",
               "atl": "AirtelTigo Money", "telecel": "Telecel Cash"}


def paystack_payment_details(data):
    """Map a Paystack charge payload to (provider, provider_reference, card_last4)."""
    auth = data.get("authorization") or {}
    channel = (data.get("channel") or auth.get("channel") or "").lower()
    last4 = ""
    if channel == "card":
        brand = (auth.get("card_type") or auth.get("brand") or "Card").strip()
        provider = brand[:1].upper() + brand[1:]
        last4 = (auth.get("last4") or "")[-4:]
    elif channel == "mobile_money":
        bank = (auth.get("bank") or "").strip()
        provider = _MOMO_LABEL.get(bank.lower(), f"{bank} MoMo" if bank else "Mobile Money")
    elif channel in ("bank", "bank_transfer", "dedicated_nuban"):
        provider = (auth.get("bank") or "Bank transfer").strip()
    else:
        provider = (auth.get("bank") or channel or "").strip()
    reference = str(data.get("receipt_number") or auth.get("receiver_bank_account_number")
                    or data.get("id") or "")
    return provider[:40], reference[:64], last4


# --------------------------------------------------------------------------
# Change quantity (staff, order detail -> Edit quantity)
# --------------------------------------------------------------------------
def _recompute_totals(order):
    order.vat_amount = _vat_included(order.total_amount)


def _confirm_top_up(payment, order, campaign, *, actor=None):
    """A change-quantity top-up was paid: hold it in escrow and only now add
    the extra units to the order and to the campaign's committed_units."""
    delta = payment.quantity_delta
    ledger.post(source_type=JournalSource.PAYMENT,
                description=f"Escrow hold (quantity top-up) for order {order.code}",
                source_id=payment.id, actor=actor, legs=[
                    ledger.debit(chart.CASH_PAYSTACK, payment.amount,
                                 order_id=order.id, customer_id=order.customer_id),
                    ledger.credit(chart.CUSTOMER_ESCROW, payment.amount,
                                  order_id=order.id, customer_id=order.customer_id)])
    old = order.quantity
    order.quantity = old + delta
    order.total_amount = to_money(order.total_amount + payment.amount)
    _recompute_totals(order)
    fields = ["quantity", "total_amount", "vat_amount", "updated_at"]
    late = (order.status != enums.OrderStatus.AWAITING_MOQ
            or order.escrow_state != enums.EscrowState.HELD)
    if late:
        # Paid after the PO was issued / escrow moved: keep the money held and
        # put the order on hold so ops can decide (ship extra or refund).
        order.is_held = True
        order.hold_reason = "Quantity top-up paid after the order left awaiting-MOQ; review."
        fields += ["is_held", "hold_reason"]
    order.save(update_fields=fields)
    OrderItem.objects.filter(order=order).update(quantity=order.quantity)
    _log(order, "quantity_increased",
         f"Top-up of {payment.amount} received; quantity {old} -> {order.quantity}.",
         actor=actor)
    if late:
        return
    before = campaign.committed_units
    campaign.committed_units = before + delta
    cfields = ["committed_units", "updated_at"]
    crossed = (before < campaign.moq_target <= campaign.committed_units
               and campaign.status in JOINABLE)
    if crossed:
        campaign_transition(campaign, CampaignStatus.TARGET_MET)
        from apps.campaigns.hooks import on_target_met
        on_target_met(campaign, via="payment")
        cfields.append("status")
    campaign.save(update_fields=cfields)
    if crossed:
        _log(order, "moq_reached",
             f"Campaign {campaign.code} reached MOQ "
             f"({campaign.committed_units}/{campaign.moq_target}).")
    from apps.engagement.saved_alerts import after_units_change
    after_units_change(campaign, before)              # "price drop" to people who saved it


@transaction.atomic
@audited("order_quantity_changed", "order", ref=lambda r, a: r[0]["order"].code,
         target_id=lambda r, a: r[0]["order"].id,
         pre=lambda a: {"from": Order.objects.get(id=a["order_id"]).quantity},
         meta=lambda r, a: {"to": a["quantity"],
                            "refund_code": r[0]["refund"].code if r[0]["refund"] else None,
                            "top_up": str(r[0]["payment"].amount) if r[0]["payment"] else None},
         when=lambda r, a: not r[1])
def change_quantity(order_id, *, quantity, actor, idempotency_key=""):
    """Increase: create a top-up payment for (new - old) x the locked unit price;
    units count only once it is paid. Decrease: queue a partial refund now.

    Returns (result, replayed). result = {order, payment, refund, new_total,
    record}; on an idempotent replay result is the stored IdempotencyRecord."""
    from apps.common.models import IdempotencyRecord
    from apps.finance import services as fin

    order = (Order.objects.select_for_update(of=("self",))
             .select_related("customer", "chosen_tier").get(id=order_id))
    scope = f"change-quantity:{order.id}"
    if idempotency_key:
        rec = IdempotencyRecord.objects.filter(scope=scope, key=idempotency_key).first()
        if rec:
            return rec, True
    campaign = Campaign.objects.select_for_update().get(id=order.campaign_id)
    old = order.quantity

    if quantity < 1:
        raise ValidationError({"quantity": "Quantity must be at least 1; use cancel to "
                                           "remove the order."})
    if quantity == old:
        raise ValidationError({"quantity": f"The order is already {old} unit(s)."})
    if (order.status != enums.OrderStatus.AWAITING_MOQ
            or order.escrow_state != enums.EscrowState.HELD):
        raise ValidationError({"order": "Only a paid order that is still awaiting MOQ can "
                                        "change quantity."})
    if order.is_held:
        raise ValidationError({"order": "This order is on hold; release it first."})
    if order.payments.filter(status=enums.PaymentStatus.PENDING,
                             quantity_delta__gt=0).exists():
        raise ValidationError({"order": "A quantity increase is already awaiting payment."})

    if campaign.per_buyer_cap:
        others = (Order.objects.filter(customer=order.customer, campaign=campaign)
                  .exclude(id=order.id).exclude(status=enums.OrderStatus.CANCELLED)
                  .aggregate(q=Sum("quantity"))["q"] or 0)
        if others + quantity > campaign.per_buyer_cap:
            raise ValidationError(
                {"quantity": f"Exceeds the per-buyer cap of {campaign.per_buyer_cap}."})

    unit = order.unit_price_locked
    payment = refund = None
    if quantity > old:
        if not can_join(campaign):
            raise ValidationError({"campaign": "This campaign is not open for more units."})
        delta = quantity - old
        amount = to_money(unit * delta)
        last = order.payments.exclude(channel=enums.PaymentChannel.WALLET) \
            .order_by("-created_at").first()
        payment = Payment.objects.create(
            order=order, channel=(last.channel if last else enums.PaymentChannel.MOBILE_MONEY),
            amount=amount, quantity_delta=delta, purpose="quantity",
            idempotency_key=uuid.uuid4().hex,
            paystack_reference=f"eks_{secrets.token_hex(12)}")
        new_total = to_money(order.total_amount + amount)
        _log(order, "quantity_increase_requested",
             f"Quantity {old} -> {quantity}; awaiting payment of {amount}.", actor=actor)
    else:
        if campaign.status not in JOINABLE:
            raise ValidationError({"order": "This group buy has reached its target; the "
                                            "quantity can no longer be reduced."})
        delta = old - quantity
        diff = to_money(unit * delta)
        refund = fin.queue_partial_refund(order, diff, actor=actor,
                                          reason="quantity decrease", notify=False)
        order.quantity = quantity
        order.total_amount = to_money(order.total_amount - diff)
        _recompute_totals(order)
        order.save(update_fields=["quantity", "total_amount", "vat_amount",
                                  "wallet_applied", "updated_at"])
        OrderItem.objects.filter(order=order).update(quantity=quantity)
        campaign.committed_units = max(0, campaign.committed_units - delta)
        campaign.save(update_fields=["committed_units", "updated_at"])
        new_total = order.total_amount
        _log(order, "quantity_decreased",
             f"Quantity {old} -> {quantity}; refund {refund.code} of {diff} queued.",
             actor=actor)

    response = {"payment_link": None,
                "refund_code": refund.code if refund else None,
                "new_total": str(new_total)}
    record = None
    if idempotency_key:
        record = IdempotencyRecord.objects.create(scope=scope, key=idempotency_key,
                                                  response=response)
    return {"order": order, "payment": payment, "refund": refund, "new_total": new_total,
            "response": response, "record": record}, False


# --------------------------------------------------------------------------
# Staff-placed orders (CRM -> Place order)
# --------------------------------------------------------------------------
def _tier_for(campaign, quantity, tier_id=None):
    """Staff orders get the campaign's current band tier, like buyers."""
    from .pricing import band_tier
    t = band_tier(campaign)
    if t is None:
        raise ValidationError({"tier": "This campaign has no active price tier."})
    return t


def staff_place_order(*, customer, campaign, quantity, actor, payment, address=None,
                      tier_id=None):
    """payment: {"method": "momo", "reference", "provider"?} | {"method": "cash",
    "received_by"} | {"method": "payment_link"}. MoMo/cash are recorded as a
    manual payment and held in escrow at once (caller enforces the money
    permission); payment_link leaves the order unpaid and returns the link."""
    from apps.common.text import momo_provider
    from apps.platform.services import record_audit
    if campaign.status not in (CampaignStatus.LIVE, CampaignStatus.CLOSING) \
            or not can_join(campaign):
        raise ValidationError({"campaign": "Staff orders need a live campaign."})
    method = payment["method"]
    tier = _tier_for(campaign, quantity, tier_id)
    ship_to = address.as_ship_to() if address else {}
    fee = (address.delivery_fee if address and address.delivery_fee is not None
           else Decimal("0"))
    placed_via = "walk_in" if method == "cash" else "staff_whatsapp"
    with transaction.atomic():
        order, pay = checkout(
            customer=customer, campaign_id=campaign.id, tier_id=tier.id, quantity=quantity,
            delivery_fee=fee, ship_to=ship_to,
            channel=(enums.PaymentChannel.CASH if method == "cash"
                     else enums.PaymentChannel.MOBILE_MONEY),
            create_payment=(method == "payment_link"), placed_via=placed_via, source="staff")
        _log(order, "placed_by_staff", f"Placed by staff ({method}).", actor=actor)
        if method == "momo":
            provider = payment.get("provider") or momo_provider(customer.phone)[1] or \
                "Mobile Money"
            record_manual_payment(order, actor, channel=enums.PaymentChannel.MOBILE_MONEY,
                                  reference=payment["reference"], provider=provider,
                                  note=f"MoMo reference {payment['reference']}")
        elif method == "cash":
            record_manual_payment(order, actor, channel=enums.PaymentChannel.CASH,
                                  reference=f"cash_{secrets.token_hex(6)}", provider="Cash",
                                  note=f"Cash received by {payment['received_by']}")
        record_audit("staff_order", actor=actor, target_type="order", target_ref=order.code,
                     target_id=order.id, metadata={"method": method,
                                                   "total": str(order.total_amount)})
    link = None
    if method == "payment_link" and pay is not None:
        init = init_paystack(pay, email=customer.email)
        link = init.get("authorization_url")
        from apps.notifications import api as notif
        notif.queue_direct(customer, "sms",
                           f"Pay GHS {pay.amount:,.2f} for ekatostore order {order.code}: {link}",
                           dedupe_key=f"paylink:{pay.id}", related_order_id=order.id)
    order.refresh_from_db()
    return order, link



def _refund_duplicate_payment(payment, order, *, gateway_fee=None, provider="",
                              provider_reference=""):
    """A second successful payment for an order that is already paid (e.g. an
    abandoned MoMo prompt approved late). Record it and queue it for refund:
    Dr Paystack cash / Cr Refunds payable."""
    from django.conf import settings as dj

    from apps.finance import enums as fenums
    from apps.finance.models import Refund
    from apps.finance.services import _refund_code, add_working_days
    from apps.platform.services import record_audit
    payment.status = enums.PaymentStatus.SUCCEEDED
    payment.paid_at = timezone.now()
    payment.gateway_fee = gateway_fee
    payment.provider = provider or payment.provider
    payment.provider_reference = provider_reference or payment.provider_reference
    payment.failure_reason = "duplicate payment - refunded"
    payment.save(update_fields=["status", "paid_at", "gateway_fee", "provider",
                                "provider_reference", "failure_reason", "updated_at"])
    refund = Refund.objects.create(
        code=_refund_code(), order=order, amount=to_money(payment.amount),
        destination_method=order.customer.preferred_channel,
        status=fenums.RefundStatus.QUEUED,
        sla_due_at=add_working_days(timezone.now(), dj.REFUND_SLA_WORKING_DAYS))
    ledger.post(source_type=JournalSource.PAYMENT, source_id=payment.id,
                description=f"Duplicate payment on {order.code} -> refund {refund.code}", legs=[
                    ledger.debit(chart.CASH_PAYSTACK, payment.amount, order_id=order.id,
                                 customer_id=order.customer_id),
                    ledger.credit(chart.REFUNDS_PAYABLE, payment.amount, order_id=order.id,
                                  customer_id=order.customer_id, refund_id=refund.id)])
    _log(order, "duplicate_payment", f"Second payment {payment.paystack_reference} of "
                                     f"{payment.amount}; refund {refund.code} queued.")
    record_audit("duplicate_payment_refunded", actor=None, target_type="order",
                 target_id=order.id, target_ref=order.code,
                 metadata={"reference": payment.paystack_reference,
                           "amount": payment.amount, "refund_code": refund.code})
