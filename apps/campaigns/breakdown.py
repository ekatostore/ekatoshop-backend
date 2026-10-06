"""
"Where your money goes": how a group-buy price is built up, for the shop.

Uses the same numbers as accounting and checkout (po_unit_costs, the category's
duty rate, _vat_included), so the page, the receipt and the books agree:

    factory  = supplier ex-works price x FX          (when the supplier cost is set)
    duty     = category duty rate on the factory value (capped at freight + duty)
    shipping = the rest of landed cost (freight, port, clearing)
    vat      = VAT inside the price (only when prices include VAT)
    ekatostore = price - VAT - landed cost          (never negative)

Without a supplier cost, landed cost can't be split: one "product, shipping &
duty" part instead. Parts always add up to the price exactly (rounding goes to
Ekatostore's part). If the price doesn't cover landed cost, nothing is shown.

Customers never see supplier identity. How much they see is a setting:
campaign.price_breakdown = off | percent (default) | amounts.
"""
from decimal import Decimal

from apps.common.money import to_money

LABELS = {
    "factory": ("Factory price", "What the manufacturer charges per unit."),
    "shipping": ("Shipping & clearing", "Freight to Ghana, port handling and the clearing agent."),
    "duty": ("Import duty", "Customs duty on the goods, paid at the port."),
    "landed": ("Product, shipping & duty", "The product delivered to Ghana with duty paid."),
    "vat": ("VAT & levies", "Taxes included in the price."),
    "ekatostore": ("Ekatostore", "Our share: sourcing, quality checks, escrow and support."),
}


def _mode():
    from apps.platform.services import get_settings
    mode = str(get_settings("campaign").get("price_breakdown", "percent"))
    return mode if mode in ("off", "percent", "amounts") else "percent"


def price_breakdown(campaign, price, *, mode=None):
    """The breakdown of `price` (GHS) for `campaign`, or None when it's off or unknown."""
    mode = mode or _mode()
    if mode == "off" or price is None:
        return None
    from apps.catalog.models import effective_duty_class
    from apps.fulfillment.services import po_unit_costs
    from apps.orders.services import _vat_included
    from apps.platform.services import get_settings

    price = to_money(Decimal(str(price)))
    if price <= 0 or not (campaign.landed_cost_ghs or campaign.landed_cost_cny):
        return None
    cost = po_unit_costs(campaign)
    landed = to_money(cost["landed_ghs"])
    if landed <= 0:
        return None

    vat_included = str(get_settings("tax").get("vat_display", "included")) == "included"
    vat = _vat_included(price) if vat_included else Decimal("0.00")
    # The price doesn't cover landed cost (a data-entry slip - e.g. a GHS figure in
    # the CNY field - or a deliberate loss): any split would be false, so show none.
    # Ops sees the negative margin on the campaign page.
    if price - vat < landed:
        return None
    fee = to_money(price - vat - landed)

    parts = []
    if cost["split"] and cost["freight_duty_ghs"] is not None:
        factory = to_money(cost["unit_cost_ghs"])
        freight_duty = to_money(cost["freight_duty_ghs"])
        dc = effective_duty_class(campaign.category) if campaign.category_id else None
        rate = Decimal(str(dc.duty_rate or 0)) if dc else Decimal("0")
        duty = min(freight_duty, to_money(factory * rate / 100))
        parts += [("factory", factory), ("shipping", to_money(freight_duty - duty)), ("duty", duty)]
    else:
        parts.append(("landed", landed))
    if vat > 0:
        parts.append(("vat", vat))
    parts.append(("ekatostore", fee))

    # Exact sum: any rounding difference lands on Ekatostore's part.
    drift = price - sum(a for _, a in parts)
    key, amt = parts[-1]
    parts[-1] = (key, max(Decimal("0.00"), to_money(amt + drift)))

    total = sum(a for _, a in parts) or price
    out = []
    for key, amount in parts:
        if amount <= 0 and key not in ("ekatostore",):
            continue
        label, hint = LABELS[key]
        row = {"key": key, "label": label, "hint": hint,
               "percent": round(float(amount / total * 100), 1)}
        if mode == "amounts":
            row["amount"] = f"{amount:.2f}"
        out.append(row)
    return {
        "mode": mode,
        "price": f"{price:.2f}",
        "vat_included": vat_included,
        "split": bool(cost["split"]),
        "parts": out,
        "note": "Delivery is added at checkout.",
    }
