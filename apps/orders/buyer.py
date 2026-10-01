"""
The buyer's view of an order: status line, timeline, events, tracking,
receipt, list groups. Never names the supplier, PO or factory city (D2).
"""
import io
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

STAGE_LABELS = {"dispatched": "Shipped", "in_transit": "At sea", "customs": "Clearing customs",
                "warehouse": "At our warehouse", "out_for_delivery": "Out for delivery",
                "delivered": "Delivered"}
HIDDEN_EVENTS = {"held", "placed_by_staff", "duplicate_payment", "notification", "note"}


# ------------------------------------------------------------------ list
def group_filter(qs, group):
    if group == "open":
        return qs.filter(status__in=["awaiting_moq", "ordered"]).exclude(escrow_state="pending")
    if group == "in_transit":
        return qs.filter(status="in_transit")
    if group == "completed":
        return qs.filter(status="delivered")
    if group == "refunds":
        return qs.filter(Q(status="cancelled") | Q(refunds__isnull=False)).distinct()
    return qs


def counts(customer):
    from .models import Order
    base = Order.objects.filter(customer=customer)
    return {g: group_filter(base, g).count()
            for g in ("open", "in_transit", "completed", "refunds")}


# ------------------------------------------------------------------ pieces
def cancelled_info(o):
    if o.status != "cancelled":
        return None, None
    ev = o.events.filter(type__startswith="cancel").order_by("-created_at").first()
    if o.cancel_reason == "campaign_failed":
        by = "campaign_failed"
    elif o.events.filter(type="cancelled_by_staff").exists():
        by = "staff"
    else:
        by = "buyer"
    return (ev.created_at if ev else o.updated_at), by


def latest_refund(o):
    r = o.refunds.order_by("-created_at").first()
    if not r:
        return None
    from apps.finance.services import refund_destination
    d = refund_destination(r)
    return {"id": str(r.id), "code": r.code, "amount": str(r.amount), "status": r.status,
            "destination_method": d["method"], "destination_provider": d["provider"],
            "destination_masked": d["masked"], "expected_by": r.sla_due_at,
            "completed_at": r.completed_at}


def status_label(o):
    c = o.campaign
    if o.status == "cancelled":
        _, by = cancelled_info(o)
        r = latest_refund(o)
        tail = f" · refund {r['status']}" if r and r["status"] != "completed" else \
            (" · refunded" if r else "")
        return {"campaign_failed": "Campaign failed", "staff": "Cancelled"}.get(
            by, "Cancelled by you") + tail
    if o.escrow_state == "pending":
        return "Awaiting payment"
    if o.status == "awaiting_moq":
        left = max(0, c.moq_target - c.committed_units)
        return f"Waiting for MOQ · {left} unit{'s' if left != 1 else ''} to go" if left \
            else "MOQ reached"
    if o.status == "ordered":
        return "Supplier order placed"
    if o.status == "in_transit":
        stage = o.shipment.current_stage if o.shipment_id else ""
        return f"In transit · {STAGE_LABELS.get(stage, 'on its way').lower()}"
    return "Delivered" if o.status == "delivered" else o.status.replace("_", " ").title()


def campaign_card(o):
    from apps.orders.pricing import band_tier, tier_states
    c = o.campaign
    t = band_tier(c)
    _, rows = tier_states(c)
    nxt = next((unlock for _t, st, unlock in rows if st == "upcoming"), None)
    img = next(iter(c.images.all()), None)
    return {"id": str(c.id), "code": c.code, "title": c.title,
            "image_url": img.url if img else None, "moq_target": c.moq_target,
            "committed_units": c.committed_units, "deadline": c.deadline, "status": c.status,
            "current_tier": {"label": t.label, "unit_price_ghs": str(t.unit_price_ghs)} if t
            else None, "units_to_next_tier": nxt}


def ship_to(o):
    s = o.ship_to_snapshot or {}
    return {"name": s.get("recipient_name") or o.customer.full_name,
            "phone": s.get("phone") or o.customer.phone, "line1": s.get("line1"),
            "area": s.get("area"), "city": s.get("city"), "region": s.get("region"),
            "notes": s.get("notes")} if s else None


def _units_at_join(o):
    from .models import Order
    before = (Order.objects.filter(campaign=o.campaign, created_at__lte=o.created_at,
                                   escrow_state__in=["held", "released", "refunded"])
              .aggregate(s=Sum("quantity"))["s"] or 0)
    return before


def timeline(o):
    from apps.fulfillment.models import PurchaseOrder
    c = o.campaign
    paid = o.payments.filter(status="succeeded").order_by("paid_at").first()
    po = PurchaseOrder.objects.filter(campaign=c).first()
    ship = o.shipment if o.shipment_id else None
    ev = {e.to_stage: e.stage_date for e in ship.events.all()} if ship else {}
    est = (ship.stage_estimates or {}) if ship else {}
    cancelled_at, by = cancelled_info(o)
    steps = [("joined", "Joined", o.created_at, True,
              f"{_units_at_join(o)} of {c.moq_target} units at the time"),
             ("paid", "Paid", paid.paid_at if paid else None, bool(paid), None)]
    if o.status == "cancelled":
        steps.append(("cancelled", "Campaign missed MOQ" if by == "campaign_failed"
                      else "Cancelled", cancelled_at, "failed", None))
    else:
        steps += [
            ("moq", "MOQ reached", c.target_met_at, bool(c.target_met_at),
             f"{c.committed_units} / {c.moq_target}" if c.target_met_at else None),
            ("supplier_order", "Supplier order placed", po.issued_at if po else None,
             po is not None, None),
            ("shipped", "Shipped", ev.get("dispatched") or est.get("dispatched"),
             "dispatched" in ev, None),
            ("customs", "Clearing customs", ev.get("customs") or est.get("customs"),
             "customs" in ev, f"{ship.route_destination} since {ev['customs']:%d %b}"
             if ship and "customs" in ev and ship.route_destination else None),
            ("delivered", "Delivered", ev.get("delivered") or est.get("delivered"),
             o.status == "delivered", None)]
    out, current = [], False
    for key, label, date, done, detail in steps:
        if done == "failed":
            state = "failed"
        elif done:
            state = "done"
        elif not current:
            state, current = "current", True
        else:
            state = "upcoming"
        d = date.isoformat() if hasattr(date, "isoformat") else date
        out.append({"stage": key, "label": label, "date": d, "estimated": state
                    in ("current", "upcoming") and bool(d), "state": state, "detail": detail})
    return out


def events(o):
    rows = []
    for e in o.events.exclude(type__in=HIDDEN_EVENTS).order_by("created_at"):
        rows.append({"at": e.created_at, "text": e.description or e.type.replace("_", " "),
                     "reference": None})
    for p in o.payments.filter(status="succeeded"):
        rows.append({"at": p.paid_at, "text": f"Paid GHS {p.amount:,.2f} · "
                     f"{p.provider or p.channel}", "reference": p.provider_reference
                     or p.paystack_reference})
    for r in o.refunds.all():
        rows.append({"at": r.created_at, "text": f"Refund {r.code} · GHS {r.amount:,.2f} "
                     f"({r.status})", "reference": r.code})
    return sorted(rows, key=lambda x: x["at"] or timezone.now())


# ------------------------------------------------------------------ tracking
def tracking(o):
    ship = o.shipment if o.shipment_id else None
    if ship is None:
        return {"shipment_code": None, "mode": None, "route": None, "stage": None,
                "stage_label": None, "eta": None, "exception": False, "events": [],
                "stages": [], "updates": [], "detail": "Not yet shipped."}
    from apps.campaigns.shop import estimated_delivery
    ev = {e.to_stage: e.stage_date for e in ship.events.all()}
    est = ship.stage_estimates or {}
    order_stages = ["factory", "sea", "customs", "warehouse", "delivered"]
    reached = {"factory": True, "sea": "dispatched" in ev or "in_transit" in ev,
               "customs": "customs" in ev, "warehouse": "warehouse" in ev,
               "delivered": o.status == "delivered" or "delivered" in ev}
    s2d = {"factory": None, "sea": ev.get("dispatched") or est.get("dispatched"),
           "customs": ev.get("customs") or est.get("customs"),
           "warehouse": ev.get("warehouse") or est.get("warehouse"),
           "delivered": ev.get("delivered") or est.get("delivered")}
    places = {"factory": "Supplier factory",
              "sea": " → ".join(x for x in (ship.route_origin, ship.route_destination) if x)
              or None, "customs": ship.route_destination or None,
              "warehouse": ship.warehouse_location or None,
              "delivered": (o.ship_to_snapshot or {}).get("area") or
              (o.ship_to_snapshot or {}).get("city")}
    labels = {"factory": "Made at the factory", "sea": "Shipped", "customs": "Customs",
              "warehouse": "Our warehouse", "delivered": "Delivered"}
    stages, current = [], False
    for k in order_stages:
        if reached[k]:
            st = "done"
        elif not current:
            st, current = "current", True
        else:
            st = "upcoming"
        d = s2d[k]
        stages.append({"key": k, "label": labels[k], "place": places[k],
                       "date": d.isoformat() if hasattr(d, "isoformat") else d,
                       "estimated": st != "done", "state": st})
    updates = [{"at": e.stage_date, "text": f"{STAGE_LABELS.get(e.to_stage, e.to_stage)}"
                f"{' · new ETA ' + e.new_eta if e.new_eta else ''}"}
               for e in ship.events.order_by("-stage_date", "-created_at")]
    last = ship.events.order_by("-created_at").values_list("created_at", flat=True).first()
    return {"shipment_code": ship.code, "mode": ship.mode, "batch_units": ship.units,
            "route": " → ".join(x for x in (ship.route_origin, ship.route_destination) if x)
            or None, "eta": ship.eta,
            "events": [{"to_stage": e.to_stage, "stage_date": e.stage_date,
                        "new_eta": e.new_eta} for e in ship.events.order_by("created_at")],
            "stage": ship.current_stage, "stage_label": STAGE_LABELS.get(ship.current_stage),
            "last_update_at": last or ship.updated_at,
            "delivery_estimate": estimated_delivery(o.campaign), "stages": stages,
            "updates": updates, "buyer_note": ship.buyer_note or None,
            "delay_note": ship.delay_note or None,
            "exception": ship.exception_flag}


# ------------------------------------------------------------------ receipt
def receipt(o):
    from apps.platform.services import get_settings
    company, tax = get_settings("company"), get_settings("tax")
    pay = o.payments.filter(status="succeeded").order_by("paid_at").first()
    goods = (o.unit_price_locked * o.quantity).quantize(Decimal("0.01"))
    return {"number": f"RC-{o.code}", "issued_at": pay.paid_at if pay else o.created_at,
            "document": "Payment receipt - not a GRA VAT invoice",
            "seller": {"name": company.get("name"), "address": company.get("address") or None,
                       "tin": company.get("tin") or tax.get("tin") or None},
            "billed_to": {"name": o.customer.full_name, "phone": o.customer.phone,
                          "email": o.customer.email or None, "address": ship_to(o)},
            "lines": [{"description": o.campaign.product.title, "campaign_code": o.campaign.code,
                       "tier": o.chosen_tier.label if o.chosen_tier_id else None,
                       "qty": o.quantity, "unit": str(o.unit_price_locked), "total": str(goods)}],
            "delivery": str(o.delivery_fee),
            "vat": {"rate": str(tax.get("vat_pct", 15)), "amount": str(o.vat_amount),
                    "included": tax.get("vat_display", "included") == "included"},
            "wallet_applied": str(o.wallet_applied or 0), "total": str(o.total_amount),
            "payment": {"method": (pay.provider or pay.channel) if pay else None,
                        "reference": (pay.provider_reference or pay.paystack_reference)
                        if pay else None, "paid_at": pay.paid_at if pay else None},
            "notes": "Prices include import duty. Keep this receipt for returns and refunds."}


def receipt_pdf(o):
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table
    r = receipt(o)
    st = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A5, leftMargin=28, rightMargin=28, topMargin=28,
                            bottomMargin=28, title=r["number"])
    line = r["lines"][0]
    rows = [["Item", "Qty", "Unit", "Total"],
            [f"{line['description']} (#{line['campaign_code']})", line["qty"], line["unit"],
             line["total"]],
            ["Delivery", "", "", r["delivery"]]]
    if Decimal(r["wallet_applied"]) > 0:
        rows.append(["Wallet credit", "", "", f"-{r['wallet_applied']}"])
    rows.append(["Total (GHS)", "", "", r["total"]])
    parts = [Paragraph(f"<b>{r['seller']['name'] or 'ekatostore'}</b>", st["Title"]),
             Paragraph(r["document"], st["Normal"]),
             Paragraph(f"Receipt {r['number']} · {r['issued_at']:%d %b %Y}", st["Normal"]),
             Paragraph(f"Billed to {r['billed_to']['name']} · {r['billed_to']['phone']}",
                       st["Normal"]), Spacer(1, 8), Table(rows), Spacer(1, 8),
             Paragraph(f"VAT {r['vat']['rate']}% {'included' if r['vat']['included'] else 'added'}"
                       f": GHS {r['vat']['amount']}", st["Normal"]),
             Paragraph(f"Paid by {r['payment']['method'] or '-'} · ref "
                       f"{r['payment']['reference'] or '-'}", st["Normal"]),
             Spacer(1, 6), Paragraph(r["notes"], st["Italic"])]
    if r["seller"]["tin"]:
        parts.insert(2, Paragraph(f"TIN {r['seller']['tin']}", st["Normal"]))
    doc.build(parts)
    return buf.getvalue(), f"receipt-{o.code}.pdf"
