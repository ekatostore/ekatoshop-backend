"""Catalog helpers: supplier performance from POs and receipts."""
from decimal import Decimal


def supplier_stats():
    """{supplier_id: {po_count, avg_lead_days, on_time_rate, defect_rate}}.

    avg_lead_days  - issued -> received, over received POs.
    on_time_rate   - % of received POs received on or before their ETA.
    defect_rate    - % of units short on receipt (units_received vs units) across
                     received shipment lines for the supplier's POs.
    """
    from apps.fulfillment.models import PurchaseOrder, ShipmentLine
    out = {}
    for po in PurchaseOrder.objects.only("supplier_id", "issued_at", "received_at", "eta"):
        st = out.setdefault(po.supplier_id, {"po_count": 0, "_lead": [], "_ontime": []})
        st["po_count"] += 1
        if po.received_at:
            st["_lead"].append((po.received_at - po.issued_at).total_seconds() / 86400)
            if po.eta:
                st["_ontime"].append(po.received_at.date() <= po.eta)
    for ln in (ShipmentLine.objects.filter(units_received__isnull=False)
               .select_related("purchase_order").only("units", "units_received",
                                                      "purchase_order__supplier_id")):
        st = out.setdefault(ln.purchase_order.supplier_id,
                            {"po_count": 0, "_lead": [], "_ontime": []})
        st["_units"] = st.get("_units", 0) + ln.units
        st["_short"] = st.get("_short", 0) + max(0, ln.units - ln.units_received)
    for st in out.values():
        lead = st.pop("_lead")
        ontime = st.pop("_ontime")
        units, short = st.pop("_units", 0), st.pop("_short", 0)
        st["avg_lead_days"] = (str(Decimal(sum(lead) / len(lead)).quantize(Decimal("0.1")))
                               if lead else None)
        st["on_time_rate"] = (str(Decimal(100 * sum(ontime) / len(ontime)).quantize(
            Decimal("0.01"))) if ontime else None)
        st["defect_rate"] = (str(Decimal(100 * short / units).quantize(Decimal("0.01")))
                             if units else None)
    return out



def live_campaigns_by_duty_class():
    """{duty_class_id: live/closing campaign count}, by each campaign's category's
    effective (possibly inherited) duty class."""
    from apps.campaigns.models import Campaign

    from .models import Category, effective_duty_class
    cats = {c.id: c for c in Category.objects.select_related("duty_class", "parent")}
    eff = {}
    for cid, c in cats.items():
        d = effective_duty_class(c)
        eff[cid] = d.id if d else None
    out = {}
    for row in Campaign.objects.filter(status__in=["live", "closing"]).values("category_id"):
        k = eff.get(row["category_id"])
        if k:
            out[k] = out.get(k, 0) + 1
    return out


def landed_example(duty_class, cif):
    """What ₵`cif` of goods (CIF) costs landed in this class. Freight/clearing
    share = (clearing_agent_fee + port_handling_fee) per container, allocated
    by value over the average container value of recent shipments. Volume and
    weight aren't recorded per product, so those allocations fall back to value."""
    from apps.fulfillment.models import PurchaseOrder, Shipment
    from apps.platform.services import get_settings
    tax = get_settings("tax")
    fees = Decimal(str(tax.get("clearing_agent_fee", 0))) + Decimal(str(tax.get("port_handling_fee", 0)))
    values = []
    for s in Shipment.objects.order_by("-created_at")[:10]:
        po_ids = set(s.lines.values_list("purchase_order_id", flat=True))
        v = sum((po.total_ghs or 0 for po in PurchaseOrder.objects.filter(id__in=po_ids)),
                Decimal("0"))
        if v > 0:
            values.append(v)
    cif = Decimal(str(cif))
    duty = (cif * duty_class.duty_rate / 100).quantize(Decimal("0.01"))
    if values:
        avg = sum(values) / len(values)
        share = (fees * cif / avg).quantize(Decimal("0.01"))
        basis = "value_from_recent_shipments"
    else:
        avg, share = None, (cif * Decimal("0.145")).quantize(Decimal("0.01"))
        basis = "estimate_no_shipments_yet"
    alloc = tax.get("freight_allocation", "per_unit_volume")
    note = ("Allocated by value." if alloc == "per_unit_value" else
            f"'{alloc}' needs product volume/weight, which isn't recorded yet - allocated by "
            f"value instead.")
    return {"cif": str(cif), "duty_rate": str(duty_class.duty_rate), "duty": str(duty),
            "freight_clearing": str(share), "landed": str(cif + duty + share),
            "basis": basis, "containers_sampled": len(values),
            "avg_container_value": None if avg is None else str(avg.quantize(Decimal("0.01"))),
            "per_container_fees": str(fees), "allocation": alloc, "note": note}


def reprice_margins_for_duty_change(duty_class, old_rate, actor=None):
    """Duty rate changed: update landed_cost_ghs (margin basis) on live campaigns
    in this class. Buyer tier prices are never touched. Needs the campaign's
    supplier_unit_cost_cny to size the duty change; others are skipped."""
    from apps.campaigns.models import Campaign, FxRate
    from apps.platform.services import record_audit

    from .models import effective_duty_class
    delta_pct = Decimal(duty_class.duty_rate) - Decimal(old_rate)
    updated, skipped = [], 0
    for c in Campaign.objects.filter(status__in=["live", "closing"]).select_related(
            "category", "fx_rate"):
        d = effective_duty_class(c.category) if c.category_id else None
        if not d or d.id != duty_class.id:
            continue
        fx = c.fx_rate or FxRate.current()
        if c.supplier_unit_cost_cny is None or not fx or c.landed_cost_ghs is None:
            skipped += 1
            continue
        goods = Decimal(c.supplier_unit_cost_cny) * fx.effective_rate
        c.landed_cost_ghs = (c.landed_cost_ghs + goods * delta_pct / 100).quantize(Decimal("0.01"))
        c.save(update_fields=["landed_cost_ghs", "updated_at"])
        updated.append(c.code)
    record_audit("duty_rate_changed", actor=actor, target_type="duty_class",
                 target_id=duty_class.id, target_ref=duty_class.name,
                 metadata={"old": str(old_rate), "new": str(duty_class.duty_rate),
                           "campaigns_updated": updated, "campaigns_skipped": skipped})
    return updated, skipped
