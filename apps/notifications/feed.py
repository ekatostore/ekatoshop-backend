"""
The buyer's in-app notifications: one FeedItem per event and person, whatever
channels it also went out on. Plus per-topic preferences for the outside
channels (SMS / push / WhatsApp / email). Money, refund and security messages
are always sent.
"""
from datetime import timedelta

from django.utils import timezone

# topic (or template key for direct sends) -> (kind, category, preference)
TOPICS = {
    "campaign.moq_reached": ("moq_reached", "campaigns", "moq_reached"),
    "campaign.t_minus_24h": ("closing_soon", "campaigns", "closing_soon"),
    "campaign.failed": ("campaign_failed", "campaigns", None),
    "campaign.cancelled": ("campaign_failed", "campaigns", None),
    "shipment.created": ("shipment_update", "orders", "shipping_updates"),
    "shipment.stage_change": ("shipment_update", "orders", "shipping_updates"),
    "shipment.exception": ("shipment_update", "orders", "shipping_updates"),
    "refund.queued": ("refund_queued", "refunds", None),
    "refund.failed": ("refund_queued", "refunds", None),
    "refund.completed": ("refund_completed", "refunds", None),
    "refund.store_credit": ("refund_completed", "refunds", None),
}
TEMPLATES = {
    "campaign_nudge": ("units_left", "campaigns", "closing_soon"),
    "deadline_extended": ("closing_soon", "campaigns", "closing_soon"),
    "delivery_today": ("shipment_update", "orders", "shipping_updates"),
    "moq_reached_v2": ("moq_reached", "campaigns", "moq_reached"),
    "on_hold": ("account", "orders", None),
    "quantity_changed": ("account", "orders", None),
    "order_cancelled_staff": ("account", "orders", None),
}
PREF_KEYS = ("moq_reached", "shipping_updates", "closing_soon")
TITLES = {
    "moq_reached": "{campaign_title} reached its minimum order",
    "closing_soon": "{campaign_title} is closing soon",
    "units_left": "{campaign_title}: a few units left to unlock",
    "campaign_failed": "{campaign_title} didn't reach its minimum order",
    "shipment_update": "Shipping update for your order",
    "delivered": "Your order was delivered",
    "refund_queued": "Your refund is on its way",
    "refund_completed": "Your refund has been paid",
    "new_campaign": "New group buy: {campaign_title}",
    "account": "Update on your order",
}


def classify(topic, template_key=None, ctx=None):
    kind, cat, pref = TEMPLATES.get(template_key or "") or TOPICS.get(topic) or \
        ("account", "account", None)
    if kind == "shipment_update" and (ctx or {}).get("stage") == "delivered":
        kind = "delivered"
    return kind, cat, pref


def prefs(customer):
    saved = customer.notification_prefs or {}
    out = {k: bool(saved.get(k, True)) for k in PREF_KEYS}
    out["marketing_whatsapp"] = bool(customer.marketing_whatsapp_opt_in)
    return out


def wants_outside(customer, pref_key):
    return pref_key is None or prefs(customer).get(pref_key, True)


def write(*, event_id, topic, template_key, customer, ctx, related, body, subject=""):
    from apps.orders.models import Order

    from .models import FeedItem
    kind, cat, _ = classify(topic, template_key, ctx)
    try:
        title = subject or TITLES[kind].format_map(_Safe(ctx))
    except Exception:  # noqa: BLE001
        title = TITLES.get(kind, "Update")
    link_type, link_id = "", None
    if related.get("related_refund_id"):
        link_type, link_id = "refund", related["related_refund_id"]
    elif related.get("related_order_id"):
        link_type, link_id = "order", related["related_order_id"]
    elif related.get("related_campaign_id"):
        link_type, link_id = "campaign", related["related_campaign_id"]
    elif ctx.get("shipment_code"):
        from apps.fulfillment.models import Shipment
        o = Order.objects.filter(customer=customer, shipment_id__in=Shipment.objects.filter(
            code=ctx["shipment_code"]).values("id")) \
            .values_list("id", flat=True).first()
        if o:
            link_type, link_id = "order", o
    FeedItem.objects.get_or_create(
        dedupe_key=f"{event_id}:{customer.id}"[:160],
        defaults={"customer": customer, "kind": kind, "category": cat, "title": title[:160],
                  "body": body or "", "link_type": link_type, "link_id": link_id})


class _Safe(dict):
    def __missing__(self, key):
        return "Your group buy" if key == "campaign_title" else ""


def purge():
    from .models import FeedItem
    return FeedItem.objects.filter(created_at__lt=timezone.now() - timedelta(days=90)).delete()[0]
