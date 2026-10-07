"""
Fulfillment services.

release_and_issue_po() is the MOQ-reached saga: it releases every held order's
escrow into revenue and issues one PurchaseOrder - all in a single atomic
transaction (all-or-nothing), guarded for idempotency (one PO per campaign) and
gated to Owner/Finance at the view (money movement). The broadcast is written to
the transactional outbox, never delivered inside the money transaction.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign
from apps.campaigns.services import transition as campaign_transition
from apps.common.money import to_money
from apps.common.outbox import emit
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource
from apps.orders.enums import EscrowState, OrderStatus
from apps.orders.models import Order, OrderEvent

from . import enums
from .models import PurchaseOrder, PurchaseOrderLine, SupplierPayment

PO_STAGE_ORDER = [
    enums.POStage.ISSUED, enums.POStage.DEPOSIT_SENT, enums.POStage.DEPOSIT_CONFIRMED,
    enums.POStage.IN_PRODUCTION, enums.POStage.SHIPPED, enums.POStage.RECEIVED,
]


from apps.platform.audit import audited  # noqa: E402


def _generate_po_code():
    return f"PO-{489 + PurchaseOrder.objects.count():04d}"


def _release_order(order, actor):
    """Post the escrow->revenue release for one order and mark it ordered."""
    total = order.total_amount
    vat = order.vat_amount
    delivery = order.delivery_fee
    revenue = to_money(total - vat - delivery)

    legs = [ledger.debit(chart.CUSTOMER_ESCROW, total,
                         order_id=order.id, customer_id=order.customer_id)]
    if vat > 0:
        legs.append(ledger.credit(chart.VAT_PAYABLE, vat, order_id=order.id))
    if delivery > 0:
        legs.append(ledger.credit(chart.DELIVERY_INCOME, delivery, order_id=order.id))
    legs.append(ledger.credit(chart.SALES_REVENUE, revenue,
                              order_id=order.id, customer_id=order.customer_id))
    # Released money is the company's: move it from holding to operating cash.
    legs.append(ledger.debit(chart.CASH_OPERATING, total, order_id=order.id))
    legs.append(ledger.credit(chart.CASH_HOLDING, total, order_id=order.id))

    ledger.post(source_type=JournalSource.RELEASE, legs=legs, actor=actor,
                source_id=order.id,
                description=f"Release escrow for order {order.code}")

    order.escrow_state = EscrowState.RELEASED
    order.status = OrderStatus.ORDERED
    order.save(update_fields=["escrow_state", "status", "updated_at"])
    OrderEvent.objects.create(order=order, type="ordered", actor=actor,
                              description="Funds released; supplier order placed.")


@transaction.atomic
def release_and_issue_po(campaign_id, actor, allow_below_moq=False, notify_buyers=True):
    """Release escrow + issue the PO. Owner/Finance only (enforced at view).

    Normally requires the campaign to have reached its target. With
    allow_below_moq=True an admin can deliberately proceed below MOQ (e.g. the
    supplier accepts a short order) - a conscious override, recorded in audit."""
    campaign = Campaign.objects.select_for_update().get(id=campaign_id)

    if PurchaseOrder.objects.filter(campaign=campaign).exists():
        raise ValidationError({"campaign": "A purchase order has already been issued."})
    if campaign.committed_units < 1:
        raise ValidationError({"campaign": "No paid orders to fulfil."})
    if not allow_below_moq:
        if campaign.status != CampaignStatus.TARGET_MET:
            raise ValidationError({"campaign": "Campaign has not reached its target. "
                                   "Use allow_below_moq to proceed deliberately."})
        if campaign.committed_units < campaign.moq_target:
            raise ValidationError({"campaign": "Committed units are below the MOQ."})
    elif campaign.status not in {CampaignStatus.LIVE, CampaignStatus.CLOSING,
                                 CampaignStatus.TARGET_MET}:
        raise ValidationError({"campaign": "This campaign can no longer be fulfilled."})

    # proceeding below MOQ from a live/closing campaign transitions it forward
    if campaign.status in {CampaignStatus.LIVE, CampaignStatus.CLOSING}:
        campaign_transition(campaign, CampaignStatus.TARGET_MET)
        campaign.save(update_fields=["status", "updated_at"])

    held = list(Order.objects.select_for_update().filter(
        campaign=campaign, escrow_state=EscrowState.HELD, status=OrderStatus.AWAITING_MOQ))
    for order in held:
        _release_order(order, actor)

    supplier = campaign.supplier
    units = campaign.committed_units
    cost = po_unit_costs(campaign)
    eta = (timezone.now().date()
           + timedelta(days=supplier.lead_time_max or 30))

    po = PurchaseOrder.objects.create(
        code=_generate_po_code(), supplier=supplier, campaign=campaign,
        units=units, total_cny=to_money(cost["unit_cost_cny"] * units),
        total_ghs=to_money(cost["unit_cost_ghs"] * units), fx_rate=campaign.fx_rate,
        incoterm=supplier.incoterm, payment_terms=supplier.payment_terms,
        eta=eta, issued_by=actor, issued_at=timezone.now())
    PurchaseOrderLine.objects.create(
        po=po, product=campaign.product,
        description=po_line_description(campaign),
        unit_cost_cny=to_money(cost["unit_cost_cny"]), quantity=units,
        amount_cny=to_money(cost["unit_cost_cny"] * units))

    accrue_freight_duty(po, campaign, units, actor)
    # Keep the catalog's planning figures in step with the latest real campaign.
    product = campaign.product
    product.landed_cost_last = campaign.landed_cost_ghs or product.landed_cost_last
    if campaign.supplier_unit_cost_cny is not None:
        product.supplier_unit_cost_cny = campaign.supplier_unit_cost_cny
    product.save(update_fields=["landed_cost_last", "supplier_unit_cost_cny", "updated_at"])

    if notify_buyers:
        emit("campaign.moq_reached", {"campaign_id": str(campaign.id), "po_code": po.code,
                                      "order_count": len(held), "units": units,
                                      "template": "moq_reached_v2"})
    from apps.platform.services import record_audit
    below = campaign.committed_units < campaign.moq_target
    record_audit("release_and_issue_po", actor=actor, target_type="campaign",
                 target_ref=campaign.code, target_id=campaign.id,
                 metadata={"po_code": po.code, "units": units, "orders": len(held),
                           "below_moq": below})
    return po


@transaction.atomic
def record_supplier_payment(po_id, *, kind, amount=None, actor, bank_ref="",
                            wire_confirmation_url="", amount_cny=None, method=""):
    """Record an outbound supplier payment and post it to the ledger (paid
    from operating cash). Give `amount` (GHS), or `amount_cny` and it is
    converted at the PO's FX rate. Owner/Finance only (enforced at view)."""
    po = PurchaseOrder.objects.select_for_update(of=("self",)).select_related("fx_rate").get(id=po_id)
    if amount is None:
        if amount_cny is None:
            raise ValidationError({"amount": "Give amount (GHS) or amount_cny."})
        rate = _po_rate(po)
        if rate is None:
            raise ValidationError({"amount_cny": "No FX rate on this PO; give amount in GHS."})
        amount = to_money(Decimal(amount_cny) * rate)
    amount = to_money(amount)
    if amount <= 0:
        raise ValidationError({"amount": "Amount must be positive."})

    if kind == enums.SupplierPaymentKind.DEPOSIT:
        legs = [
            ledger.debit(chart.SUPPLIER_PREPAYMENT, amount,
                         po_id=po.id, supplier_id=po.supplier_id),
            ledger.credit(chart.CASH_OPERATING, amount,
                          po_id=po.id, supplier_id=po.supplier_id),
        ]
        entry = ledger.post(source_type=JournalSource.SUPPLIER_PAYMENT, legs=legs,
                            actor=actor, source_id=po.id,
                            description=f"Deposit for {po.code}")
        now = timezone.now()
        po.deposit_sent_at = po.deposit_sent_at or now
        po.deposit_confirmed_at = po.deposit_confirmed_at or now
        if po.stage in (enums.POStage.ISSUED, enums.POStage.DEPOSIT_SENT):
            po.stage = enums.POStage.DEPOSIT_CONFIRMED
        po.save(update_fields=["stage", "deposit_sent_at", "deposit_confirmed_at",
                               "updated_at"])
    else:  # balance: recognise COGS, clear prepayment, pay the balance
        prior = sum((p.amount for p in po.payments.filter(
            kind=enums.SupplierPaymentKind.DEPOSIT)), Decimal("0"))
        total = to_money(prior + amount)
        legs = [ledger.debit(chart.COGS, total, po_id=po.id, supplier_id=po.supplier_id)]
        if prior > 0:
            legs.append(ledger.credit(chart.SUPPLIER_PREPAYMENT, prior,
                                      po_id=po.id, supplier_id=po.supplier_id))
        legs.append(ledger.credit(chart.CASH_OPERATING, amount,
                                  po_id=po.id, supplier_id=po.supplier_id))
        entry = ledger.post(source_type=JournalSource.SUPPLIER_PAYMENT, legs=legs,
                            actor=actor, source_id=po.id,
                            description=f"Balance for {po.code}")

    sp = SupplierPayment.objects.create(
        po=po, kind=kind, amount=amount, amount_cny=amount_cny, method=method or "",
        bank_ref=bank_ref,
        wire_confirmation_url=wire_confirmation_url, journal_entry=entry,
        confirmed_by=actor, paid_at=timezone.now())
    from apps.platform.services import record_audit
    record_audit("supplier_payment", actor=actor, target_type="po", target_ref=po.code,
                 metadata={"kind": kind, "amount": str(amount)})
    return sp


@transaction.atomic
@audited("po_stage_advanced", "purchase_order", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         pre=lambda a: {"from": PurchaseOrder.objects.get(id=a["po_id"]).stage},
         meta=lambda r, a: {"to": r.stage})
def advance_po_stage(po_id, to_stage, actor):
    """Forward-only PO stage advance (Ops). Money is not moved here."""
    po = PurchaseOrder.objects.select_for_update().get(id=po_id)
    try:
        cur_i = PO_STAGE_ORDER.index(enums.POStage(po.stage))
        new_i = PO_STAGE_ORDER.index(enums.POStage(to_stage))
    except ValueError as exc:
        raise ValidationError({"stage": "Unknown stage."}) from exc
    if new_i <= cur_i:
        raise ValidationError({"stage": f"Cannot move backwards from '{po.stage}'."})
    po.stage = to_stage
    now = timezone.now()
    if to_stage == enums.POStage.DEPOSIT_SENT:
        po.deposit_sent_at = po.deposit_sent_at or now
    if to_stage == enums.POStage.RECEIVED:
        po.received_at = po.received_at or now
    po.save(update_fields=["stage", "deposit_sent_at", "received_at", "updated_at"])
    return po


# ============================ Shipments (6b) =============================
from .models import LastMileBooking, Shipment, ShipmentEvent, ShipmentLine  # noqa: E402

SHIP_STAGE_ORDER = [
    enums.ShipStage.DISPATCHED, enums.ShipStage.IN_TRANSIT, enums.ShipStage.CUSTOMS,
    enums.ShipStage.WAREHOUSE, enums.ShipStage.OUT_FOR_DELIVERY, enums.ShipStage.DELIVERED,
]


def _generate_shipment_code(mode):
    prefix = "BL" if mode == enums.ShipMode.SEA else "AWB"
    return f"{prefix}-{77213 + Shipment.objects.count()}"


def _order_status_for_stage(stage):
    return (OrderStatus.DELIVERED if stage == enums.ShipStage.DELIVERED
            else OrderStatus.IN_TRANSIT)


@transaction.atomic
@audited("shipment_created", "shipment", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         meta=lambda r, a: {"mode": r.mode, "po_count": len(a["po_ids"])})
def create_shipment(*, mode, route_origin, route_destination, po_ids, actor,
                    code="", eta=None, warehouse_location=""):
    pos = list(PurchaseOrder.objects.filter(id__in=po_ids))
    if not pos:
        raise ValidationError({"po_ids": "No valid purchase orders supplied."})

    shipment = Shipment.objects.create(
        code=code or _generate_shipment_code(mode), mode=mode,
        route_origin=route_origin, route_destination=route_destination,
        current_stage=enums.ShipStage.DISPATCHED, eta=eta,
        warehouse_location=warehouse_location or "")

    total_units, order_ids = 0, []
    for po in pos:
        ShipmentLine.objects.create(shipment=shipment, purchase_order=po,
                                    campaign=po.campaign, units=po.units)
        total_units += po.units
        if po.campaign_id:
            oids = list(Order.objects.filter(
                campaign_id=po.campaign_id, status=OrderStatus.ORDERED,
                shipment_id__isnull=True).values_list("id", flat=True))
            Order.objects.filter(id__in=oids).update(
                shipment_id=shipment.id, status=OrderStatus.IN_TRANSIT)
            OrderEvent.objects.bulk_create([
                OrderEvent(order_id=oid, type="shipment_dispatched", actor=actor,
                           description=f"Assigned to shipment {shipment.code}.")
                for oid in oids])
            order_ids += oids

    shipment.units = total_units
    shipment.order_count = len(order_ids)
    shipment.save(update_fields=["units", "order_count", "updated_at"])
    ShipmentEvent.objects.create(
        shipment=shipment, from_stage="", to_stage=enums.ShipStage.DISPATCHED,
        stage_date=timezone.now().date(), affected_order_count=len(order_ids),
        notified_count=len(order_ids), actor=actor)
    emit("shipment.created", {"shipment": shipment.code, "order_count": len(order_ids)})
    return shipment


@transaction.atomic
@audited("shipment_stage_advanced", "shipment", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         pre=lambda a: {"from": Shipment.objects.get(id=a["shipment_id"]).current_stage},
         meta=lambda r, a: {"to": r.current_stage, "note": a.get("note") or "",
                            "notify_channels": a.get("notify_channels")})
def advance_stage(shipment_id, to_stage, actor, *, stage_date=None, new_eta="", note="",
                  warehouse_location="", notify_channels=None):
    """notify_channels: None = the stage template's own channels; [] = don't
    message buyers; a list = send on exactly those (active) channels."""
    """Forward-only + idempotent (a double-scan to the same/earlier stage is
    rejected). One stage change fans out to every order in the container."""
    shipment = Shipment.objects.select_for_update().get(id=shipment_id)
    try:
        cur_i = SHIP_STAGE_ORDER.index(enums.ShipStage(shipment.current_stage))
        new_i = SHIP_STAGE_ORDER.index(enums.ShipStage(to_stage))
    except ValueError as exc:
        raise ValidationError({"stage": "Unknown stage."}) from exc
    if new_i <= cur_i:
        raise ValidationError(
            {"stage": f"Cannot move from '{shipment.current_stage}' to '{to_stage}'."})

    from_stage = shipment.current_stage
    order_ids = list(Order.objects.filter(shipment_id=shipment.id)
                     .values_list("id", flat=True))
    new_status = _order_status_for_stage(enums.ShipStage(to_stage))
    from apps.orders import handover
    if new_status == OrderStatus.DELIVERED and handover.required():
        # Proof of delivery: ready for handover with a code; delivered only when staff enter it.
        handover.make_ready(order_ids)
    else:
        Order.objects.filter(id__in=order_ids).update(status=new_status)
        if new_status == OrderStatus.DELIVERED:
            Order.objects.filter(id__in=order_ids, delivered_at__isnull=True) \
                .update(delivered_at=timezone.now())
    OrderEvent.objects.bulk_create([
        OrderEvent(order_id=oid, type=f"shipment_{to_stage}", actor=actor,
                   description=f"Shipment {shipment.code} -> {to_stage}.")
        for oid in order_ids])

    shipment.current_stage = to_stage
    if new_eta:
        shipment.exception_flag = False  # advancing clears a prior hold implicitly
    if warehouse_location:
        shipment.warehouse_location = warehouse_location
    shipment.save(update_fields=["current_stage", "exception_flag", "warehouse_location",
                                 "updated_at"])

    ShipmentEvent.objects.create(
        shipment=shipment, from_stage=from_stage, to_stage=to_stage,
        stage_date=stage_date or timezone.now().date(), new_eta=new_eta,
        affected_order_count=len(order_ids),
        notified_count=0 if notify_channels == [] else len(order_ids),
        actor=actor, note=note)
    if notify_channels != []:
        payload = {"shipment": shipment.code, "to_stage": to_stage,
                   "order_count": len(order_ids), "template": f"shipment.stage.{to_stage}"}
        if notify_channels:
            payload["channels"] = list(notify_channels)
        emit("shipment.stage_change", payload)
    return shipment


@transaction.atomic
@audited("shipment_line_received", "shipment", ref=lambda r, a: r.shipment.code,
         target_id=lambda r, a: r.shipment_id,
         meta=lambda r, a: {"units": r.units, "units_received": r.units_received,
                            "note": r.discrepancy_note})
def receive_line(line_id, units_received, actor, note=""):
    """Short-ship check for one PO within a container."""
    line = ShipmentLine.objects.select_for_update().get(id=line_id)
    line.units_received = units_received
    if units_received != line.units:
        line.discrepancy_note = (note or
                                 f"Short/over: expected {line.units}, got {units_received}.")
    else:
        line.discrepancy_note = ""
    line.save(update_fields=["units_received", "discrepancy_note", "updated_at"])
    return line


@transaction.atomic
@audited("shipment_exception", "shipment", ref=lambda r, a: r.code, target_id=lambda r, a: r.id,
         meta=lambda r, a: {"note": a.get("note")}, when=lambda r, a: a["flagged"])
@audited("shipment_exception_cleared", "shipment", ref=lambda r, a: r.code,
         target_id=lambda r, a: r.id, when=lambda r, a: not a["flagged"])
def set_exception(shipment_id, *, flagged, note="", actor=None):
    shipment = Shipment.objects.select_for_update().get(id=shipment_id)
    shipment.exception_flag = flagged
    shipment.exception_note = note if flagged else ""
    shipment.save(update_fields=["exception_flag", "exception_note", "updated_at"])
    if flagged:
        emit("shipment.exception", {"shipment": shipment.code, "note": note})
    from apps.notifications import staff_alerts
    if flagged:
        staff_alerts.safe(staff_alerts.shipment_exception, shipment)
    return shipment


@transaction.atomic
@audited("last_mile_booked", "shipment", ref=lambda r, a: r[0].shipment.code,
         target_id=lambda r, a: r[0].shipment_id,
         meta=lambda r, a: {"courier": a["courier"], "bookings": len(r),
                            "quoted_cost": a.get("quoted_cost")})
def book_last_mile(shipment_id, *, courier, window="", photo_proof_required=False,
                   order_id=None, order_ids=None, pickup_window="", quoted_cost=None,
                   notify_buyers=False, actor):
    """Book a courier run. order_ids books a partial run (one booking per
    order); none means the whole shipment. Returns the list of bookings."""
    shipment = Shipment.objects.get(id=shipment_id)
    start, end = parse_window(pickup_window)
    ids = [str(i) for i in (order_ids or [])] or ([str(order_id)] if order_id else [])
    on_shipment = {str(i) for i in Order.objects.filter(shipment_id=shipment.id)
                   .values_list("id", flat=True)}
    bad = [i for i in ids if i not in on_shipment]
    if bad:
        raise ValidationError({"order_ids": f"Not on shipment {shipment.code}: "
                                            f"{', '.join(bad[:5])}."})
    common = {"shipment": shipment, "courier": courier, "window": window,
              "photo_proof_required": photo_proof_required, "booked_by": actor,
              "pickup_start": start, "pickup_end": end,
              "quoted_cost": to_money(quoted_cost) if quoted_cost is not None else None}
    if ids:
        bookings = [LastMileBooking.objects.create(order_id=i, **common) for i in ids]
        orders = Order.objects.filter(id__in=ids)
    else:
        bookings = [LastMileBooking.objects.create(order=None, **common)]
        orders = Order.objects.filter(shipment_id=shipment.id).exclude(
            status=OrderStatus.CANCELLED)
    for o in orders:
        OrderEvent.objects.create(order=o, type="last_mile_booked", actor=actor,
                                  description=f"Last mile booked with {courier}"
                                              + (f" ({window})" if window else "") + ".")
    if notify_buyers:
        from apps.notifications import api as notif
        if start:
            window_text = (f", {timezone.localtime(start).strftime('%H:%M')}–"
                           f"{timezone.localtime(end).strftime('%H:%M')}")
        else:
            window_text = f", {window}" if window else ""
        notif.notify("delivery_today", [
            notif.recipient(o.customer, {"order_code": o.code, "courier": courier,
                                         "window_text": window_text},
                            related_order_id=o.id)
            for o in orders.select_related("customer")])
    return bookings


# ============================ PO preview (Confirm MOQ) =====================
def po_line_description(campaign):
    parts = [campaign.product.title]
    if campaign.variant_label:
        parts.append(campaign.variant_label)
    return " · ".join(parts)[:255]


def po_unit_costs(campaign):
    """Per-unit PO cost. With supplier_unit_cost_cny set, the supplier is paid
    that ex-works price and freight + duty is the rest of landed cost; without
    it we fall back to landed cost (freight + duty can't be split out)."""
    from apps.campaigns.models import FxRate
    fx = campaign.fx_rate or FxRate.current()
    rate = fx.effective_rate if fx else None
    landed_cny = campaign.landed_cost_cny or Decimal("0")
    landed_ghs = campaign.landed_cost_ghs
    if landed_ghs is None and rate is not None:
        landed_ghs = to_money(landed_cny * rate)
    landed_ghs = landed_ghs or Decimal("0")
    supplier_cny = campaign.supplier_unit_cost_cny
    if supplier_cny is not None and rate is not None:
        unit_ghs = to_money(supplier_cny * rate)
        return {"unit_cost_cny": supplier_cny, "unit_cost_ghs": unit_ghs,
                "landed_ghs": landed_ghs, "split": True,
                "freight_duty_ghs": max(Decimal("0"), landed_ghs - unit_ghs)}
    return {"unit_cost_cny": landed_cny, "unit_cost_ghs": landed_ghs,
            "landed_ghs": landed_ghs, "split": False, "freight_duty_ghs": None}


def po_preview(campaign):
    """Everything the Confirm MOQ dialog shows, computed exactly as
    release_and_issue_po would issue it. Nothing is written."""
    from django.db.models import Sum
    units = campaign.committed_units
    cost = po_unit_costs(campaign)
    held = Order.objects.filter(campaign=campaign, escrow_state=EscrowState.HELD,
                                status=OrderStatus.AWAITING_MOQ)
    agg = held.aggregate(total=Sum("total_amount"), vat=Sum("vat_amount"),
                         delivery=Sum("delivery_fee"))
    funds = agg["total"] or Decimal("0")
    vat = agg["vat"] or Decimal("0")
    delivery = agg["delivery"] or Decimal("0")
    goods_ghs = to_money(cost["unit_cost_ghs"] * units)
    freight = (to_money(cost["freight_duty_ghs"] * units)
               if cost["freight_duty_ghs"] is not None else None)
    po_total = to_money(goods_ghs + (freight or Decimal("0")))
    net_revenue = to_money(funds - vat - delivery)   # what becomes sales revenue
    margin = to_money(net_revenue - po_total)
    pct = (margin / net_revenue * 100).quantize(Decimal("0.1")) if net_revenue else None
    return {
        "campaign_id": str(campaign.id),
        "next_po_code": _generate_po_code(),
        "po_already_issued": PurchaseOrder.objects.filter(campaign=campaign).exists(),
        "orders_count": held.count(),
        "units": units,
        "lines": [{"description": po_line_description(campaign), "units": units,
                   "unit_cost_cny": str(to_money(cost["unit_cost_cny"])),
                   "amount_cny": str(to_money(cost["unit_cost_cny"] * units))}],
        "cost_split": cost["split"],
        "goods_ghs": str(goods_ghs),
        "freight_duty_est_ghs": str(freight) if freight is not None else None,
        "po_total_ghs": str(po_total),
        "funds_to_release_ghs": str(to_money(funds)),
        "vat_ghs": str(to_money(vat)),
        "delivery_income_ghs": str(to_money(delivery)),
        "gross_margin_ghs": str(margin),
        "gross_margin_pct": str(pct) if pct is not None else None,
    }


# ============================ Last mile ====================================
def parse_window(value):
    """'2026-10-02T09:00:00Z/2026-10-02T12:00:00Z' -> (start, end) aware datetimes."""
    from django.utils.dateparse import parse_datetime
    if not value:
        return None, None
    try:
        a, b = value.split("/", 1)
    except ValueError as exc:
        raise ValidationError({"pickup_window": "Use an ISO range 'start/end'."}) from exc
    start, end = parse_datetime(a.strip()), parse_datetime(b.strip())
    if not start or not end:
        raise ValidationError({"pickup_window": "Use an ISO range 'start/end'."})
    if timezone.is_naive(start):
        start = timezone.make_aware(start)
    if timezone.is_naive(end):
        end = timezone.make_aware(end)
    if end <= start:
        raise ValidationError({"pickup_window": "The window must end after it starts."})
    return start, end


# ============================ Money helpers ================================
def _po_rate(po):
    from apps.campaigns.models import FxRate
    fx = po.fx_rate or FxRate.current()
    return fx.effective_rate if fx else None


def po_deposit_due_cny(po):
    """Deposit still owed in CNY: deposit_pct of total_cny less deposits paid
    (CNY where recorded, else GHS converted back at the PO rate)."""
    if not po.total_cny:
        return None
    due = to_money(po.total_cny * po.deposit_pct / 100)
    rate = _po_rate(po)
    paid = Decimal("0")
    for p in po.payments.all():
        if p.kind != enums.SupplierPaymentKind.DEPOSIT:
            continue
        if p.amount_cny is not None:
            paid += p.amount_cny
        elif rate:
            paid += p.amount / rate
    return max(Decimal("0"), to_money(due - paid))


def accrue_freight_duty(po, campaign, units, actor):
    """Decision: estimate freight + duty at release, true up with real bills.
    Estimate per unit = landed cost - supplier cost; duty = the category's duty
    rate on the goods value, freight = the rest. Without a supplier cost the
    landed cost can't be split, so nothing is accrued."""
    cost = po_unit_costs(campaign)
    if not cost["split"] or not cost["freight_duty_ghs"] or units <= 0:
        return None
    total = to_money(cost["freight_duty_ghs"] * units)
    goods = to_money(cost["unit_cost_ghs"] * units)
    from apps.catalog.models import effective_duty_class
    dc = effective_duty_class(campaign.category) if campaign.category_id else None
    rate = Decimal(dc.duty_rate or 0) if dc else Decimal("0")
    duty = min(total, to_money(goods * rate / 100))
    freight = to_money(total - duty)
    legs = []
    if freight > 0:
        legs.append(ledger.debit(chart.FREIGHT_EXPENSE, freight, po_id=po.id,
                                 supplier_id=po.supplier_id))
    if duty > 0:
        legs.append(ledger.debit(chart.DUTY_EXPENSE, duty, po_id=po.id,
                                 supplier_id=po.supplier_id))
    legs.append(ledger.credit(chart.ACCRUED_FREIGHT_DUTY, total, po_id=po.id,
                              supplier_id=po.supplier_id))
    entry = ledger.post(source_type=JournalSource.ADJUSTMENT, legs=legs, actor=actor,
                        source_id=po.id,
                        description=f"Freight + duty estimate for {po.code}")
    po.freight_est_ghs, po.duty_est_ghs = freight, duty
    po.save(update_fields=["freight_est_ghs", "duty_est_ghs", "updated_at"])
    return entry


# ============================ Manual PO ====================================
@transaction.atomic
def create_manual_po(*, supplier, lines, actor, campaign=None, deposit_pct=None,
                     incoterm=None, payment_terms=None, required_ship_date=None, eta=None,
                     fx_rate=None):
    """A PO raised by hand (restock, samples, a campaign issued off-system).
    No escrow is released and nothing is posted: money moves only on pay/."""
    from apps.campaigns.models import FxRate
    if campaign is not None and PurchaseOrder.objects.filter(campaign=campaign).exists():
        raise ValidationError({"campaign": "This campaign already has a purchase order."})
    if not lines:
        raise ValidationError({"lines": "Add at least one line."})
    fx = fx_rate or (campaign.fx_rate if campaign else None) or FxRate.current()
    built, total_cny, units = [], Decimal("0"), 0
    for i, ln in enumerate(lines):
        product = ln.get("product")
        unit = ln.get("unit_cost_cny")
        if unit is None and product is not None:
            unit = product.supplier_unit_cost_cny
        if unit is None:
            raise ValidationError({"lines": f"Line {i + 1}: unit_cost_cny is required."})
        qty = int(ln["quantity"])
        desc = ln.get("description") or (product.title if product else "")
        if not desc:
            raise ValidationError({"lines": f"Line {i + 1}: add a product or description."})
        built.append((product, desc, to_money(unit), qty))
        total_cny += Decimal(unit) * qty
        units += qty
    now = timezone.now()
    po = PurchaseOrder.objects.create(
        code=_generate_po_code(), supplier=supplier, campaign=campaign, units=units,
        total_cny=to_money(total_cny),
        total_ghs=to_money(total_cny * fx.effective_rate) if fx else None,
        fx_rate=fx,
        deposit_pct=deposit_pct if deposit_pct is not None else PurchaseOrder._meta
        .get_field("deposit_pct").default,
        incoterm=incoterm if incoterm is not None else supplier.incoterm,
        payment_terms=payment_terms if payment_terms is not None else supplier.payment_terms,
        required_ship_date=required_ship_date,
        eta=eta or (now.date() + timedelta(days=supplier.lead_time_max or 30)),
        issued_by=actor, issued_at=now)
    for product, desc, unit, qty in built:
        PurchaseOrderLine.objects.create(po=po, product=product, description=desc[:255],
                                         unit_cost_cny=unit, quantity=qty,
                                         amount_cny=to_money(unit * qty))
    from apps.platform.services import record_audit
    record_audit("manual_po", actor=actor, target_type="po", target_ref=po.code,
                 metadata={"units": units, "total_cny": str(po.total_cny)})
    return po


# ============================ Send PO ======================================
@transaction.atomic
def send_po(po_id, *, to_email, actor, message=""):
    from apps.common import emails
    from apps.common.mailer import send_branded
    from apps.platform.services import get_settings

    from .pdf import render_po_pdf
    po = PurchaseOrder.objects.select_related("supplier", "campaign", "fx_rate").get(id=po_id)
    to_email = to_email or po.supplier.email
    if not to_email:
        raise ValidationError({"to": "The supplier has no email; give one."})
    company = get_settings("company")
    reply_to = [company["email"]] if company.get("email") else None
    name = (company.get("name") or "Ekatostore").strip()
    name = "Ekatostore" if name.lower() == "ekatostore" else name
    rows = [
        ("Product", po.campaign.product.title if po.campaign_id and getattr(po.campaign, "product_id", None) else ""),
        ("Quantity", f"{po.units:,} units"),
        ("Total", f"¥{po.total_cny:,.2f}" if po.total_cny is not None else ""),
        ("Incoterm", po.incoterm),
        ("Payment terms", po.payment_terms or (f"{po.deposit_pct:g}% deposit" if po.deposit_pct else "")),
        ("Ship by", po.required_ship_date.strftime("%d %b %Y") if po.required_ship_date else ""),
    ]
    send_branded(to_email, emails.purchase_order(po.code, name, message=message, rows=rows),
                 attachments=[(f"{po.code}.pdf", render_po_pdf(po), "application/pdf")],
                 reply_to=reply_to, tags={"type": "purchase_order"})
    po.sent_at, po.sent_to = timezone.now(), to_email
    po.save(update_fields=["sent_at", "sent_to", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("po_sent", actor=actor, target_type="po", target_ref=po.code,
                 metadata={"to": to_email})
    return po


# ============================ Shipment bills (true-up) ======================
@transaction.atomic
@audited("shipment_cost_recorded", "shipment", ref=lambda r, a: r.shipment.code,
         target_id=lambda r, a: r.shipment_id,
         meta=lambda r, a: {"kind": r.kind, "amount": r.amount_ghs, "variance": r.variance_ghs,
                            "reference": r.reference})
def record_shipment_cost(shipment_id, *, kind, amount_ghs, actor, vendor="", reference="",
                         paid_at=None, note="", final=True):
    """Pay a freight or duty bill from operating cash against the accrual.
    final=True trues up: the shipment's expense for this kind becomes exactly
    the bills recorded so far (variance posted to the expense account)."""
    from .models import ShipmentCost
    shipment = Shipment.objects.select_for_update().get(id=shipment_id)
    amount = to_money(amount_ghs)
    if amount <= 0:
        raise ValidationError({"amount_ghs": "Amount must be positive."})
    expense = chart.FREIGHT_EXPENSE if kind == "freight" else chart.DUTY_EXPENSE
    ledger.post(source_type=JournalSource.ADJUSTMENT, actor=actor, source_id=shipment.id,
                description=f"{kind.title()} bill {reference or ''} for {shipment.code}".strip(),
                legs=[ledger.debit(chart.ACCRUED_FREIGHT_DUTY, amount),
                      ledger.credit(chart.CASH_OPERATING, amount)])
    cost = ShipmentCost.objects.create(
        shipment=shipment, kind=kind, amount_ghs=amount, vendor=vendor, reference=reference,
        paid_at=paid_at or timezone.now(), note=note, recorded_by=actor)
    if final:
        est_field = "freight_est_ghs" if kind == "freight" else "duty_est_ghs"
        trued_field = "freight_trued_up_ghs" if kind == "freight" else "duty_trued_up_ghs"
        po_ids = set(shipment.lines.values_list("purchase_order_id", flat=True))
        estimated = sum((getattr(po, est_field) for po in
                         PurchaseOrder.objects.filter(id__in=po_ids)), Decimal("0"))
        actual = sum((c.amount_ghs for c in shipment.costs.filter(kind=kind)), Decimal("0"))
        variance = to_money(actual - estimated - getattr(shipment, trued_field))
        if variance:
            legs = ([ledger.debit(expense, variance),
                     ledger.credit(chart.ACCRUED_FREIGHT_DUTY, variance)] if variance > 0
                    else [ledger.debit(chart.ACCRUED_FREIGHT_DUTY, -variance),
                          ledger.credit(expense, -variance)])
            ledger.post(source_type=JournalSource.ADJUSTMENT, actor=actor,
                        source_id=shipment.id, legs=legs,
                        description=f"{kind.title()} true-up for {shipment.code}")
            setattr(shipment, trued_field, to_money(getattr(shipment, trued_field) + variance))
            shipment.save(update_fields=[trued_field, "updated_at"])
            cost.variance_ghs = variance
            cost.save(update_fields=["variance_ghs", "updated_at"])
    return cost


def shipment_cost_summary(shipment):
    po_ids = set(shipment.lines.values_list("purchase_order_id", flat=True))
    pos = list(PurchaseOrder.objects.filter(id__in=po_ids))
    out = {}
    for kind in ("freight", "duty"):
        est = sum((getattr(p, f"{kind}_est_ghs") for p in pos), Decimal("0"))
        actual = sum((c.amount_ghs for c in shipment.costs.all() if c.kind == kind),
                     Decimal("0"))
        out[kind] = {"estimated_ghs": str(to_money(est)), "actual_ghs": str(to_money(actual)),
                     "trued_up_ghs": str(getattr(shipment, f"{kind}_trued_up_ghs"))}
    return out


# ============================ Stage estimates / tracking import =============
def set_stage_estimates(shipment_id, estimates):
    from datetime import date
    shipment = Shipment.objects.get(id=shipment_id)
    clean = dict(shipment.stage_estimates or {})
    for stage, value in (estimates or {}).items():
        if stage not in enums.ShipStage.values:
            raise ValidationError({"estimates": f"Unknown stage '{stage}'."})
        if value in (None, ""):
            clean.pop(stage, None)
            continue
        try:
            clean[stage] = date.fromisoformat(str(value)).isoformat()
        except ValueError as exc:
            raise ValidationError({"estimates": f"{stage}: use YYYY-MM-DD."}) from exc
    shipment.stage_estimates = clean
    if clean.get("delivered"):
        shipment.eta = date.fromisoformat(clean["delivered"])
    shipment.save(update_fields=["stage_estimates", "eta", "updated_at"])
    return shipment


def import_tracking(rows, actor, *, notify_channels=None):
    """Bulk tracking update. Each row: {code, stage?, stage_date?, new_eta?,
    eta?, note?}. Rows are applied independently; one bad row doesn't stop
    the rest. Returns per-row results."""
    from datetime import date
    results = []
    for i, row in enumerate(rows, start=1):
        code = str(row.get("code") or "").strip()
        res = {"row": i, "code": code}
        try:
            with transaction.atomic():
                shipment = Shipment.objects.filter(code__iexact=code).first()
                if not shipment:
                    raise ValidationError({"code": "No shipment with this code."})
                stage = (row.get("stage") or "").strip()
                changed = []
                if stage and stage != shipment.current_stage:
                    sd = row.get("stage_date")
                    advance_stage(shipment.id, stage, actor,
                                  stage_date=date.fromisoformat(sd) if sd else None,
                                  new_eta=row.get("new_eta") or "", note=row.get("note") or "",
                                  notify_channels=notify_channels)
                    changed.append("stage")
                if row.get("eta"):
                    Shipment.objects.filter(id=shipment.id).update(
                        eta=date.fromisoformat(str(row["eta"])))
                    changed.append("eta")
                res.update(status="updated" if changed else "unchanged", changed=changed)
        except ValidationError as exc:
            res.update(status="error", detail=exc.detail)
        except ValueError as exc:
            res.update(status="error", detail=str(exc))
        results.append(res)
    return results
