"""
The notification engine: consumes the transactional outbox, resolves recipients
per topic, renders the right-language template, routes to channels, computes SMS
cost, and writes the send-log. Idempotent (unique dedupe_key per event+recipient
+channel) and resumable (drain re-selects unprocessed events; dead-letters after
MAX_ATTEMPTS). Delivery lives here, fully decoupled from the money transactions
that emitted the events.
"""
import logging
import math
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Customer
from apps.campaigns.models import Campaign
from apps.common.models import OutboxEvent
from apps.finance.models import Refund
from apps.fulfillment.models import Shipment
from apps.orders.models import Order

from . import providers
from .enums import Channel, NotificationStatus, TemplateState
from .models import MessageTemplate, Notification, NotificationChannelConfig

logger = logging.getLogger("ekatostore.notifications")

SMS_SEGMENT_LEN = 160
MAX_ATTEMPTS = 5


_GSM7 = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
            "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
_GSM7_EXT = set("^{}\\[~]|€\f")


def sms_encoding(body):
    return "gsm7" if all(ch in _GSM7 or ch in _GSM7_EXT for ch in (body or "")) else "ucs2"


def sms_segments(body):
    """(segments, encoding). GSM-7: 160 chars, 153 per part (extension chars
    count double). Anything else ('-', '₵', emoji) forces UCS-2: 70 / 67."""
    body = body or ""
    enc = sms_encoding(body)
    if enc == "gsm7":
        n = sum(2 if ch in _GSM7_EXT else 1 for ch in body)
        single, part = 160, 153
    else:
        n = len(body.encode("utf-16-le")) // 2
        single, part = 70, 67
    return (1 if n <= single else math.ceil(n / part)), enc


def _segments(body):
    return sms_segments(body)[0]


def sms_unit_cost(cfg=None):
    """Per-segment SMS price: the notifications.sms_cost_per_segment setting,
    else the SMS channel config's cost."""
    from decimal import Decimal

    from apps.platform.services import get_setting
    v = get_setting("notifications", "sms_cost_per_segment", None)
    if v not in (None, ""):
        return Decimal(str(v))
    if cfg is None:
        cfg = NotificationChannelConfig.objects.filter(channel="sms").first()
    return cfg.cost if cfg else Decimal("0")


def pick_translation(translations, language, channel):
    """translations: iterable of MessageTemplateTranslation. Most specific wins:
    (language, channel) > (language, any) > (en, channel) > (en, any)."""
    by = {(t.language, t.channel or ""): t for t in translations}
    for key in ((language, channel), (language, ""), ("en", channel), ("en", "")):
        if key in by:
            return by[key]
    return None


def _render(text, ctx):
    return (text or "").format_map(defaultdict(str, ctx))


# --- recipient resolution per topic --------------------------------------
def _refund_recipients(payload):
    r = (Refund.objects.select_related("order__customer")
         .filter(code=payload.get("refund")).first())
    if not r:
        return []
    return [{"customer": r.order.customer,
             "context": {"refund_code": r.code, "amount": str(r.amount),
                         "order_code": r.order.code},
             "related": {"related_refund_id": r.id, "related_order_id": r.order_id}}]


def _campaign_buyers(campaign, ctx):
    ids = (Order.objects.filter(campaign=campaign).exclude(status="cancelled")
           .values_list("customer_id", flat=True).distinct())
    return [{"customer": c, "context": ctx,
             "related": {"related_campaign_id": campaign.id}}
            for c in Customer.objects.filter(id__in=list(ids))]


def _moq_reached(payload):
    c = Campaign.objects.filter(id=payload.get("campaign_id")).first()
    if not c:
        return []
    return _campaign_buyers(c, {"campaign_code": c.code, "campaign_title": c.title})


def _campaign_failed(payload):
    c = Campaign.objects.filter(code=payload.get("campaign")).first()
    if not c:
        return []
    return _campaign_buyers(c, {"campaign_code": c.code, "campaign_title": c.title})


def _shipment_recipients(payload):
    s = Shipment.objects.filter(code=payload.get("shipment")).first()
    if not s:
        return []
    ids = (Order.objects.filter(shipment_id=s.id)
           .values_list("customer_id", flat=True).distinct())
    ctx = _shipment_context(s, payload.get("to_stage") or s.current_stage)
    return [{"customer": c, "context": ctx, "related": {}}
            for c in Customer.objects.filter(id__in=list(ids))]


def _shipment_context(s, stage):
    eta = (s.stage_estimates or {}).get("delivered") or (s.eta.isoformat() if s.eta else "")
    return {"shipment_code": s.code, "stage": stage.replace("_", " "),
            "warehouse": s.warehouse_location or s.route_destination or "",
            "eta": eta, "eta_text": f", expected {eta}" if eta else ""}


def preview_shipment_message(shipment, stage, language="en"):
    """What buyers on this shipment would receive for `stage`, rendered with
    the shipment's own details. Nothing is sent."""
    template = None
    for key in (f"shipment.stage.{stage}", "shipment.stage_change"):
        template = (MessageTemplate.objects.filter(key=key, state=TemplateState.ACTIVE)
                    .prefetch_related("translations").first())
        if template:
            break
    recipients = (Order.objects.filter(shipment_id=shipment.id).exclude(status="cancelled")
                  .values("customer_id").distinct().count())
    if not template:
        return {"template_key": None, "channels": [], "subject": "", "body": "",
                "recipients": recipients}
    ctx = _shipment_context(shipment, stage)
    active = _active_channels()
    channels = [c for c in template.channels if c in active]
    trs = list(template.translations.all())
    bodies = {}
    for ch in channels or [""]:
        t = pick_translation(trs, language, ch)
        if t:
            bodies[ch or "default"] = {"subject": _render(t.subject, ctx),
                                       "body": _render(t.body, ctx)}
    first = next(iter(bodies.values()), {"subject": "", "body": ""})
    return {"template_key": template.key, "language": language, "channels": channels,
            "subject": first["subject"], "body": first["body"], "bodies": bodies,
            "recipients": recipients}


def sample_context(order=None, customer=None):
    """Placeholder values for a template preview, from a real order/customer
    when given, else fixed samples."""
    ctx = {"order_code": "KG-10472", "campaign_title": "Air fryer 5.5L", "campaign_code": "2041",
           "quantity": "2", "amount": "1,150.00", "refund_code": "RF-2312",
           "refund_destination": "is on its way to your Mobile Money",
           "shipment_code": "BL-77255", "stage": "customs", "courier": "Bolt Drive",
           "window_text": ", 09:00–12:00", "deadline": "Fri 10 Oct, 20:00",
           "reason": "we're checking your address", "next_step": "",
           "warehouse": "Spintex", "eta": "2026-11-02", "eta_text": ", expected 2026-11-02",
           "customer_name": "Ama"}
    if customer is None and order is not None:
        customer = order.customer
    if customer is not None:
        ctx["customer_name"] = (customer.full_name or "").split(" ")[0] or ctx["customer_name"]
    if order is not None:
        ctx.update({"order_code": order.code, "campaign_title": order.campaign.title,
                    "campaign_code": order.campaign.code, "quantity": str(order.quantity),
                    "amount": f"{order.total_amount:,.2f}",
                    "deadline": timezone.localtime(order.campaign.deadline)
                    .strftime("%a %d %b, %H:%M")})
        refund = order.refunds.order_by("-created_at").first()
        if refund:
            ctx["refund_code"] = refund.code
        if order.shipment_id:
            from apps.fulfillment.models import Shipment
            s = Shipment.objects.filter(id=order.shipment_id).first()
            if s:
                ctx.update(_shipment_context(s, s.current_stage))
    return ctx


def render_template(template, *, channel, language="en", body=None, subject=None, ctx=None):
    """Render a template (or an unsaved draft body) for one channel."""
    t = pick_translation(list(template.translations.all()), language, channel)
    ctx = ctx or sample_context()
    text = _render(body if body is not None else (t.body if t else ""), ctx)
    subj = _render(subject if subject is not None else (t.subject if t else ""), ctx)
    out = {"channel": channel, "language": t.language if t and body is None else language,
           "subject": subj, "body": text, "characters": len(text)}
    if channel == Channel.SMS:
        seg, enc = sms_segments(text)
        out.update(segments=seg, encoding=enc, cost=str(seg * sms_unit_cost()))
    return out


def _direct_recipients(payload):
    """`notify.customers`: an explicit recipient list from apps.notifications.api."""
    rows = payload.get("recipients") or []
    by_id = {str(c.id): c for c in Customer.objects.filter(
        id__in=[r.get("customer_id") for r in rows])}
    out = []
    for r in rows:
        c = by_id.get(str(r.get("customer_id")))
        if c:
            out.append({"customer": c, "context": r.get("context") or {},
                        "related": r.get("related") or {}})
    return out


REGISTRY = {
    "notify.customers": _direct_recipients,
    "refund.queued": _refund_recipients,
    "refund.completed": _refund_recipients,
    "refund.failed": _refund_recipients,
    "refund.store_credit": _refund_recipients,
    "campaign.moq_reached": _moq_reached,
    "campaign.failed": _campaign_failed,
    "campaign.cancelled": _campaign_failed,        # same audience: the campaign's buyers
    "campaign.t_minus_24h": _campaign_failed,
    "shipment.created": _shipment_recipients,
    "shipment.stage_change": _shipment_recipients,
    "shipment.exception": _shipment_recipients,
}


# Money confirmations still go out on a channel set to "receipts only".
RECEIPT_TOPICS = {"refund.queued", "refund.completed", "refund.store_credit", "refund.failed"}


def _alert_not_connected(channel):
    """Tell settings admins (once per channel per day) that messages are failing on
    a switched-on channel with no provider - e.g. a missing API key."""
    from apps.notifications import staff_alerts
    label = providers.CHANNEL_LABEL.get(channel, channel)
    staff_alerts.safe(
        staff_alerts.emit, "channel_not_connected",
        title=f"{label} messages aren't being delivered",
        body=f"{label} is switched on but has no provider set up, so its messages are marked failed. "
             "Connect the provider, or switch the channel off in Settings -> Channel providers.",
        tone="bad", dedupe_key=f"channel_not_connected:{channel}:{timezone.localdate().isoformat()}",
    )


def _active_channels():
    return {c.channel: c for c in NotificationChannelConfig.objects.filter(is_active=True)}


def _to_address(customer, channel):
    if channel == Channel.EMAIL:
        # An address that hard-bounced or reported us as spam is never emailed again.
        from .models import EmailSuppression
        if not customer.email or EmailSuppression.objects.filter(email__iexact=customer.email).exists():
            return ""
        return customer.email
    if channel == Channel.PUSH:
        return f"push:{customer.id}"
    return customer.phone   # sms / whatsapp


@transaction.atomic
def process_event(event):
    handler = REGISTRY.get(event.topic)
    if handler is None:
        return {"skipped": "no_handler"}
    # A payload may name a template to use instead of the topic's own (e.g.
    # moq_reached_v2); if that template is missing/inactive we fall back.
    template = None
    for key in (event.payload.get("template"), event.topic):
        if not key:
            continue
        template = (MessageTemplate.objects
                    .filter(key=key, state=TemplateState.ACTIVE)
                    .prefetch_related("translations").first())
        if template:
            break
    if not template:
        return {"skipped": "no_template"}

    active = _active_channels()
    wanted = event.payload.get("channels") or template.channels
    channels = [c for c in wanted if c in active
                and (active[c].mode != "receipts_only" or event.topic in RECEIPT_TOPICS)]
    translations = list(template.translations.all())
    sms_cost = sms_unit_cost(active.get(Channel.SMS)) if Channel.SMS in active else 0
    sent = 0

    from . import feed
    for r in handler(event.payload):
        customer = r["customer"]
        ctx = r["context"]
        related = r.get("related", {})
        tkey = template.key
        _kind, _cat, pref_key = feed.classify(event.topic, tkey, ctx)
        ftr = pick_translation(translations, customer.language, "push")
        try:
            feed.write(event_id=event.id, topic=event.topic, template_key=tkey,
                       customer=customer, ctx=ctx, related=related,
                       body=_render(ftr.body, ctx) if ftr else "",
                       subject=_render(ftr.subject, ctx) if ftr and ftr.subject else "")
        except Exception:  # noqa: BLE001 - the feed must never block a send
            logger.exception("feed write failed")
        if not feed.wants_outside(customer, pref_key):
            continue

        for channel in channels:
            tr = pick_translation(translations, customer.language, channel)
            if not tr:
                continue
            body = _render(tr.body, ctx)
            subject = _render(tr.subject, ctx)
            dedupe = f"{event.id}:{customer.id}:{channel}"
            notif, created = Notification.objects.get_or_create(
                dedupe_key=dedupe,
                defaults={"recipient": customer, "template": template, "channel": channel,
                          "subject": subject, "body": body, **related})
            if not created:
                continue  # idempotent: already handled on a prior run
            seg = _segments(body) if channel == Channel.SMS else 0
            cfg = active[channel]
            notif.segments = seg
            notif.cost = (seg * sms_cost) if channel == Channel.SMS else cfg.cost
            try:
                ok, pid = providers.send(channel, to=_to_address(customer, channel),
                                         subject=subject, body=body, idempotency_key=f"notif-{notif.id}",
                                         tags={"topic": getattr(event, "topic", "") or "event"})
            except providers.NotConnected as exc:
                ok, pid = False, ""
                notif.error = str(exc)[:255]
                _alert_not_connected(channel)
            notif.provider_message_id = pid
            notif.status = NotificationStatus.SENT if ok else NotificationStatus.FAILED
            notif.sent_at = timezone.now() if ok else None
            notif.save()
            if ok:
                sent += 1
    return {"sent": sent}


def drain_outbox(limit=200):
    """Process unprocessed outbox events. Idempotent + dead-letters poison events."""
    processed = 0
    events = (OutboxEvent.objects.filter(processed_at__isnull=True,
                                         attempts__lt=MAX_ATTEMPTS)
              .order_by("created_at")[:limit])
    for ev in events:
        try:
            with transaction.atomic():
                process_event(ev)
                ev.processed_at = timezone.now()
                ev.error = ""
                ev.save(update_fields=["processed_at", "error", "updated_at"])
        except Exception as exc:  # noqa: BLE001 - dead-letter, don't halt the drain
            logger.exception("Outbox event %s failed", ev.id)
            ev.attempts += 1
            ev.error = str(exc)[:500]
            ev.save(update_fields=["attempts", "error", "updated_at"])
        processed += 1
    return processed


def send_queued(limit=200):
    """Deliver Notification rows written directly as `queued` (nudges, staff
    messages, scheduled sends). Rows with a future `scheduled_for` wait.
    Returns how many rows were attempted."""
    from django.db.models import Q
    active = _active_channels()
    now = timezone.now()
    attempted = 0
    with transaction.atomic():
        rows = list(
            Notification.objects.select_for_update(skip_locked=True)
            .select_related("recipient")
            .filter(status=NotificationStatus.QUEUED)
            .filter(Q(scheduled_for__isnull=True) | Q(scheduled_for__lte=now))
            .order_by("created_at")[:limit])
        for notif in rows:
            attempted += 1
            cfg = active.get(notif.channel)
            to = _to_address(notif.recipient, notif.channel)
            if cfg is None or not to:
                notif.status = NotificationStatus.SKIPPED
                notif.error = "channel inactive" if cfg is None else "no address"
                notif.save(update_fields=["status", "error", "updated_at"])
                continue
            seg = _segments(notif.body) if notif.channel == Channel.SMS else 0
            notif.segments = seg
            notif.cost = (seg * sms_unit_cost(cfg)) if notif.channel == Channel.SMS else cfg.cost
            try:
                ok, pid = providers.send(notif.channel, to=to, subject=notif.subject,
                                         body=notif.body, idempotency_key=f"notif-{notif.id}")
            except providers.NotConnected as exc:    # expected while a channel has no provider: no traceback
                ok, pid = False, ""
                notif.error = str(exc)[:255]
                _alert_not_connected(notif.channel)
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the batch
                logger.exception("Sending notification %s failed", notif.id)
                ok, pid = False, ""
                notif.error = str(exc)[:255]
            notif.provider_message_id = pid or ""
            notif.status = NotificationStatus.SENT if ok else NotificationStatus.FAILED
            notif.sent_at = timezone.now() if ok else None
            notif.save()
    return attempted
