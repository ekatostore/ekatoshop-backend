"""
Delivery fee = item size x delivery zone (+ extra units), or free warehouse pickup.

  size    small | medium | large | xl   - the product's, else its category's
  zone    matched on the address's town/area (first zone that matches); region-only
          addresses in Greater Accra count as "outskirts"; anything else is the last zone
  rate    money.delivery_rates[zone][size]; null = not delivered (warehouse pickup only)
  extra   each extra unit: money.delivery_extra_unit[size] (a GHS amount, or "full")
  pickup  free; ON/OFF is money.warehouse_pickup_enabled (the one switch in Ops);
          money.pickup holds only the wording/region. xl is pickup only, so while pickup
          is off, extra-large items can't be ordered.

A delivery fee staff set on a saved address still wins. Free delivery over
money.free_delivery_over applies to small and medium items only.
"""
import re
from decimal import Decimal

from apps.common.money import to_money

SIZE_LABEL = {"small": "Small item", "medium": "Medium item", "large": "Large item", "xl": "Extra-large item"}

DEFAULT_ZONES = [
    {"key": "central_accra", "label": "Central Accra",
     "towns": ["Accra", "Osu", "Labone", "Cantonments", "Airport", "East Legon", "Legon", "Madina", "Adenta",
               "Spintex", "Dansoman", "Kaneshie", "Achimota", "Lapaz", "Dzorwulu", "Tesano", "Teshie", "Nungua",
               "Haatso", "Dome", "Kwabenya", "Abelemkpe", "Roman Ridge", "Ridge", "Asylum Down", "Adabraka",
               "Kokomlemle", "Lartebiokorshie", "Korle Bu", "Mamprobi", "Odorkor", "Abeka", "Darkuman",
               "Kasoa Road", "North Kaneshie", "Taifa", "Ofankor", "Sakumono", "Lashibi"],
     "regions": []},
    {"key": "accra_outskirts", "label": "Accra outskirts",
     "towns": ["Kasoa", "Tema", "Ashaiman", "Dodowa", "Amasaman", "Pokuase", "Prampram", "Ada", "Afienya",
               "Oyarifa", "Ashongman", "Weija", "Ngleshie Amanfro"],
     "regions": ["Greater Accra"]},
    {"key": "kumasi", "label": "Kumasi",
     "towns": ["Kumasi", "Ejisu", "Suame", "Tafo", "Bantama", "Asokwa", "Ahodwo", "Santasi", "Kwadaso",
               "Adum", "Abuakwa", "Atonsu"],
     "regions": []},
    {"key": "regional_capitals", "label": "Regional capitals",
     "towns": ["Takoradi", "Sekondi", "Cape Coast", "Koforidua", "Ho", "Tamale", "Sunyani", "Bolgatanga", "Wa",
               "Techiman", "Dambai", "Goaso", "Nalerigu", "Damongo", "Sefwi Wiawso", "Obuasi"],
     "regions": []},
    {"key": "rest", "label": "Rest of Ghana", "towns": [], "regions": []},
]
DEFAULT_RATES = {
    "central_accra":     {"small": 35, "medium": 60, "large": 200, "xl": None},
    "accra_outskirts":   {"small": 50, "medium": 90, "large": 300, "xl": None},
    "kumasi":            {"small": 70, "medium": 120, "large": 450, "xl": None},
    "regional_capitals": {"small": 80, "medium": 140, "large": 550, "xl": None},
    "rest":              {"small": 100, "medium": 180, "large": 700, "xl": None},
}
DEFAULT_EXTRA_UNIT = {"small": 10, "medium": 30, "large": "full", "xl": "full"}
DEFAULT_PICKUP = {"region": "Greater Accra",
                  "location": "Ekatostore warehouse, Spintex, Accra - we'll text you the exact address and opening hours."}


def _cfg():
    from apps.platform.services import get_settings
    m = get_settings("money")
    return (m.get("delivery_zones") or DEFAULT_ZONES, m.get("delivery_rates") or DEFAULT_RATES,
            m.get("delivery_extra_unit") or DEFAULT_EXTRA_UNIT,
            {**DEFAULT_PICKUP, **(m.get("pickup") or {}), "enabled": bool(m.get("warehouse_pickup_enabled"))},
            m.get("free_delivery_over", "never"))


def size_for(campaign):
    p = getattr(campaign, "product", None)
    if p is not None and getattr(p, "delivery_size", ""):
        return p.delivery_size
    cat = getattr(campaign, "category", None) or getattr(p, "category", None)
    return getattr(cat, "delivery_size", "") or "medium"


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def zone_for(*, address=None, region=None, ship_to=None, zones=None):
    """The first zone whose towns match the address's area/city (whole words), else whose
    regions match; else the last zone."""
    zones = zones or _cfg()[0]
    st = ship_to or {}
    place = " ".join(_norm(x) for x in (getattr(address, "area", "") if address else st.get("area"),
                                        getattr(address, "city", "") if address else st.get("city"),
                                        getattr(address, "line1", "") if address else st.get("line1") or st.get("address")))
    reg = _norm(region or (address.region if address else "") or st.get("region"))
    for z in zones:
        if any(re.search(rf"\b{re.escape(_norm(t))}\b", place) for t in z.get("towns", []) if t):
            return z
    for z in zones:
        if reg and any(_norm(r) == reg or _norm(r) in reg for r in z.get("regions", []) if r):
            return z
    return zones[-1]


def quote_delivery(*, campaign, quantity=1, subtotal=Decimal("0"), address=None, region=None, ship_to=None):
    """{method, fee, available, size, zone, ...} - the fee and why (shown at checkout)."""
    zones, rates, extra_rule, pickup, free_over = _cfg()
    size = size_for(campaign)
    base = {"size": size, "size_label": SIZE_LABEL.get(size, size),
            "pickup": {"available": bool(pickup.get("enabled")), "location": pickup.get("location", "")}}
    if (ship_to or {}).get("pickup"):
        if not pickup.get("enabled"):
            return {**base, "method": "pickup", "available": False, "fee": "0.00",
                    "reason": "Warehouse pickup isn't available right now."}
        return {**base, "method": "pickup", "available": True, "fee": "0.00", "zone": None,
                "reason": "Collect from our warehouse - free."}
    zone = zone_for(address=address, region=region, ship_to=ship_to, zones=zones)
    out = {**base, "method": "delivery", "zone": zone["key"], "zone_label": zone["label"]}
    if address is not None and getattr(address, "delivery_fee", None) is not None:
        return {**out, "available": True, "fee": str(to_money(address.delivery_fee)),
                "reason": "Delivery fee agreed for this address."}
    rate = (rates.get(zone["key"]) or {}).get(size)
    if rate is None:
        return {**out, "available": False, "fee": "0.00",
                "reason": (f"{SIZE_LABEL.get(size, 'This item')}s are collected from our warehouse - choose pickup."
                           if pickup.get("enabled") else
                           f"{SIZE_LABEL.get(size, 'This item')}s can't be delivered here yet. Contact us to arrange it.")}
    if size in ("small", "medium") and free_over not in (None, "", "never") \
            and Decimal(str(subtotal)) >= Decimal(str(free_over)):
        return {**out, "available": True, "fee": "0.00", "reason": "Free delivery on this order."}
    rate = Decimal(str(rate))
    extra = max(0, int(quantity) - 1)
    rule = extra_rule.get(size, "full")
    extra_fee = rate * extra if rule == "full" else Decimal(str(rule or 0)) * extra
    fee = to_money(rate + extra_fee)
    why = f"{SIZE_LABEL.get(size, 'Item')} to {zone['label']}"
    if extra:
        why += f" (+{extra} more)"
    return {**out, "available": True, "fee": str(fee), "rate": str(to_money(rate)), "extra_units": extra,
            "extra_fee": str(to_money(extra_fee)), "reason": why}


def pickup_ship_to():
    p = _cfg()[3]
    return {"pickup": True, "region": p.get("region") or "Greater Accra", "location": p.get("location", "")}
