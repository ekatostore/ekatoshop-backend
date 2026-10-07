"""
Pricing the storefront shows and checkout charges - one place.

Tiers are **campaign-wide bands on committed (paid) units**. The server picks
the tier: the band containing `committed_units` when the order is created,
before this order's units. Each buyer keeps the price they joined at (D1).
"""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.common.money import to_money

PRICE_HOLD = timedelta(minutes=30)
ACCRA_REGIONS = {"greater accra", "accra"}


def _lo(t):
    return t.min_quantity or 0


def _hi(t):
    return t.max_quantity if t.max_quantity is not None else float("inf")


def active_tiers(campaign):
    return sorted([t for t in campaign.tiers.all() if t.is_active], key=lambda t: t.sequence)


def band_tier(campaign, units=None):
    """The tier whose band contains `units` (default committed_units)."""
    units = campaign.committed_units if units is None else units
    tiers = active_tiers(campaign)
    if not tiers:
        return None
    for t in tiers:
        if _lo(t) <= units <= _hi(t):
            return t
    reached = [t for t in tiers if _lo(t) <= units]
    return (reached[-1] if reached else tiers[0])


def tier_states(campaign):
    """[{…tier, state: closed|current|upcoming, units_to_unlock}] for the shop."""
    current = band_tier(campaign)
    out = []
    for t in active_tiers(campaign):
        if current and t.id == current.id:
            state, unlock = "current", 0
        elif _hi(t) < campaign.committed_units:
            state, unlock = "closed", 0
        else:
            state, unlock = "upcoming", max(0, _lo(t) - campaign.committed_units)
        out.append((t, state, unlock))
    return current, out


class TierChanged(Exception):
    def __init__(self, tier):
        super().__init__("tier_changed")
        self.tier = tier


# ------------------------------------------------------------------ delivery
def _region_of(address=None, region=None, ship_to=None):
    r = (region or (address.region if address else "") or
         (ship_to or {}).get("region") or "").strip().lower()
    return r


def delivery_fee(*, subtotal, address=None, region=None, ship_to=None, campaign=None, quantity=1):
    """The delivery fee (size x zone, see orders/delivery.py). Without a campaign (a
    region estimate) it prices a medium item. 0 if it isn't delivered (pickup)."""
    from .delivery import quote_delivery
    if campaign is None:
        from types import SimpleNamespace
        campaign = SimpleNamespace(product=None, category=SimpleNamespace(delivery_size="medium"))
    q = quote_delivery(campaign=campaign, quantity=quantity, subtotal=subtotal, address=address,
                       region=region, ship_to=ship_to)
    return to_money(Decimal(q["fee"])) if q["available"] else Decimal("0.00")


# ------------------------------------------------------------------ quote
def quote(*, campaign, quantity, customer=None, address=None, region=None, ship_to=None,
          use_wallet=False):
    tier = band_tier(campaign)
    if tier is None:
        from rest_framework.exceptions import ValidationError
        raise ValidationError({"campaign": "This campaign has no active price tier."})
    subtotal = to_money(tier.unit_price_ghs * quantity)
    from .delivery import quote_delivery
    delivery = quote_delivery(campaign=campaign, quantity=quantity, subtotal=subtotal, address=address,
                              region=region, ship_to=ship_to)
    fee = to_money(Decimal(delivery["fee"])) if delivery["available"] else Decimal("0.00")
    total = to_money(subtotal + fee)
    wallet = Decimal("0.00")
    if use_wallet and customer is not None:
        wallet = to_money(min(customer.wallet_balance, total))
    from apps.orders.services import _vat_included
    return {"tier": {"id": str(tier.id), "label": tier.label,
                     "unit_price_ghs": str(tier.unit_price_ghs)},
            "quantity": quantity, "subtotal": str(subtotal), "delivery_fee": str(fee),
            "delivery": delivery,
            "duty_note": "included", "vat_included": str(_vat_included(total)),
            "wallet_applied": str(wallet), "total": str(total),
            "amount_due": str(to_money(total - wallet)),
            "price_held_until": (timezone.now() + PRICE_HOLD).isoformat(),
            "units_to_moq": max(0, campaign.moq_target - campaign.committed_units)}
