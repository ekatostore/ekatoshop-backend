"""
Price-drop alerts on saved group buys: "the HP laptop you saved just moved to a
cheaper tier". Sent to people who SAVED it and haven't joined (people who joined
keep the price they joined at). In-app feed (the bell), once per saved item per
tier (dedupe_key), so a busy day never repeats it.
"""
from decimal import Decimal


def notify_price_drop(campaign, old_tier, new_tier):
    from apps.notifications.models import FeedItem
    from apps.orders.models import Order

    from .models import SavedCampaign
    if not old_tier or not new_tier or old_tier.id == new_tier.id:
        return 0
    was, now = Decimal(str(old_tier.unit_price_ghs)), Decimal(str(new_tier.unit_price_ghs))
    if now >= was:
        return 0
    joined = Order.objects.filter(campaign=campaign).exclude(status="cancelled").values("customer_id")
    n = 0
    for saved in (SavedCampaign.objects.filter(campaign=campaign).exclude(customer_id__in=joined)
                  .select_related("customer")):
        _, made = FeedItem.objects.get_or_create(
            dedupe_key=f"price_drop:{saved.id}:{new_tier.id}",
            defaults={"customer": saved.customer, "kind": "price_drop", "category": "campaigns",
                      "title": f"Price drop: {campaign.title[:120]}",
                      "body": f"Now GHS {now:,.0f} (was GHS {was:,.0f}). Join before it closes.",
                      "link_type": "campaign", "link_id": campaign.id})
        n += int(made)
    return n


def after_units_change(campaign, before_units):
    """Called after a payment adds units: alert savers if the price just dropped.
    Best-effort - a hiccup here must never roll back a payment."""
    import logging

    from django.db import transaction

    from apps.campaigns.services import tier_for_units
    try:
        with transaction.atomic():
            tiers = list(campaign.tiers.all())
            notify_price_drop(campaign, tier_for_units(campaign, before_units, tiers),
                              tier_for_units(campaign, campaign.committed_units, tiers))
    except Exception:
        logging.getLogger("ekatostore.engagement").exception("price-drop alert failed")
