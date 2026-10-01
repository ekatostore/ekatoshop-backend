"""
Small API for other apps to notify customers without knowing engine internals.

* notify(template_key, recipients) - templated, rendered in each customer's
  language, delivered on the template's channels via the outbox (so it commits
  with the calling transaction and is retried/deduped by the engine).
* queue_direct(...) - a free-text message on one explicit channel (Message
  buyer, nudges). Written as a queued Notification and delivered by
  engine.send_queued(), optionally at `scheduled_for`.
"""
from apps.common.outbox import emit

from .models import MessageTemplate, Notification


def recipient(customer, context=None, **related):
    """One recipient row. `related` accepts related_order_id / related_campaign_id
    / related_refund_id so the send shows up on those records."""
    return {"customer_id": str(customer.id if hasattr(customer, "id") else customer),
            "context": {k: ("" if v is None else str(v)) for k, v in (context or {}).items()},
            "related": {k: str(v) for k, v in related.items() if v}}


def notify(template_key, recipients):
    rows = [r for r in recipients if r]
    if not rows:
        return None
    return emit("notify.customers", {"template": template_key, "recipients": rows})


def queue_direct(customer, channel, body, *, dedupe_key, subject="", scheduled_for=None,
                 template_key=None, **related):
    """Create (idempotently, by dedupe_key) a queued notification. Returns
    (notification, created)."""
    template = (MessageTemplate.objects.filter(key=template_key).first()
                if template_key else None)
    return Notification.objects.get_or_create(
        dedupe_key=dedupe_key[:120],
        defaults={"recipient": customer, "channel": channel, "subject": subject,
                  "body": body, "template": template, "scheduled_for": scheduled_for,
                  **{k: v for k, v in related.items() if v}})
