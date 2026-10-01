"""
Campaign lifecycle - an explicit, guarded state machine.

Illegal transitions are impossible: every transition goes through `transition()`
which checks the allowed map, and the publish/extend/cancel helpers add their own
preconditions. Guard failures raise DRF ValidationError (=> HTTP 400) so views
stay thin. Auto-transitions to target_met/failed are driven by the orders flow
and the deadline job in later phases; the helpers exist and are guarded here.
"""
from decimal import Decimal

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.money import to_money

from .enums import CampaignStatus as S
from .models import Campaign, FxRate

ALLOWED = {
    S.DRAFT: {S.LIVE, S.CANCELLED},
    S.LIVE: {S.CLOSING, S.TARGET_MET, S.FAILED, S.CANCELLED},
    S.CLOSING: {S.TARGET_MET, S.FAILED, S.CANCELLED},
    S.TARGET_MET: set(),
    S.FAILED: set(),
    S.CANCELLED: set(),
}

DEFAULT_EXTENSION_LIMIT = 1  # Settings model (Phase 10) will make this configurable.


from apps.platform.audit import audited  # noqa: E402


def transition(campaign, to_status):
    frm = S(campaign.status)
    if to_status not in ALLOWED[frm]:
        raise ValidationError(
            {"status": f"Cannot move a campaign from '{frm}' to '{to_status}'."})
    campaign.status = to_status


def compute_landed_cost_ghs(landed_cost_cny, fx: FxRate):
    return to_money(Decimal(str(landed_cost_cny)) * fx.effective_rate)


def publish(campaign, actor):
    """draft -> live. Freezes the FX snapshot and computed landed cost."""
    if campaign.status != S.DRAFT:
        raise ValidationError({"status": "Only a draft campaign can be published."})
    if not campaign.tiers.filter(is_active=True).exists():
        raise ValidationError({"tiers": "Add at least one active tier before publishing."})
    if not campaign.moq_target:
        raise ValidationError({"moq_target": "Set an MOQ target before publishing."})
    if campaign.deadline <= timezone.now():
        raise ValidationError({"deadline": "The deadline must be in the future."})
    if campaign.landed_cost_cny is None:
        raise ValidationError({"landed_cost_cny": "Landed cost is required before publish."})

    fx = FxRate.current()
    if fx is None:
        raise ValidationError({"fx_rate": "No FX rate configured; add one first."})

    campaign.fx_rate = fx
    campaign.landed_cost_ghs = compute_landed_cost_ghs(campaign.landed_cost_cny, fx)
    campaign.original_deadline = campaign.deadline
    transition(campaign, S.LIVE)
    campaign.published_at = timezone.now()
    campaign.save(update_fields=[
        "fx_rate", "landed_cost_ghs", "original_deadline", "status",
        "published_at", "updated_at"])
    from apps.platform.services import record_audit
    record_audit("campaign_published", actor=actor, target_type="campaign",
                 target_ref=campaign.code, target_id=campaign.id)
    return campaign


def extension_limit():
    from apps.platform.services import get_setting
    return get_setting("campaign", "max_extensions", DEFAULT_EXTENSION_LIMIT)


@audited("campaign_deadline_extended", "campaign", ref=lambda r, a: r.code,
         target_id=lambda r, a: r.id,
         pre=lambda a: {"from": a["campaign"].deadline.isoformat()},
         meta=lambda r, a: {"to": r.deadline.isoformat(), "notify_buyers": a.get("notify_buyers")})
def extend_deadline(campaign, new_deadline, actor, limit=None, notify_buyers=False):
    if limit is None:
        limit = extension_limit()
    if campaign.status not in {S.LIVE, S.CLOSING}:
        raise ValidationError({"status": "Only a live campaign's deadline can be extended."})
    if new_deadline <= campaign.deadline:
        raise ValidationError({"deadline": "The new deadline must be later than the current one."})
    if campaign.extensions_used >= limit:
        raise ValidationError({"deadline": f"Only {limit} extension(s) allowed per campaign."})
    campaign.deadline = new_deadline
    campaign.extensions_used += 1
    campaign.save(update_fields=["deadline", "extensions_used", "updated_at"])
    if notify_buyers:
        from apps.accounts.models import Customer
        from apps.notifications import api as notif
        deadline_txt = timezone.localtime(new_deadline).strftime("%a %d %b, %H:%M")
        notif.notify("deadline_extended", [
            notif.recipient(c, {"campaign_title": campaign.title,
                                "campaign_code": campaign.code, "deadline": deadline_txt},
                            related_campaign_id=campaign.id)
            for c in Customer.objects.filter(id__in=_participant_ids(campaign))])
    return campaign


def cancel(campaign, actor, reason=""):
    transition(campaign, S.CANCELLED)
    campaign.closed_at = campaign.closed_at or timezone.now()
    campaign.save(update_fields=["status", "closed_at", "updated_at"])
    from apps.common.outbox import emit
    emit("campaign.cancelled", {"campaign": campaign.code})
    from apps.platform.services import record_audit
    record_audit("campaign_cancelled", actor=actor, target_type="campaign",
                 target_ref=campaign.code, target_id=campaign.id,
                 metadata={"reason": reason})
    return campaign


def mark_target_met(campaign):
    """Called by the orders flow when committed_units reaches MOQ (Phase 5/6)."""
    transition(campaign, S.TARGET_MET)
    campaign.save(update_fields=["status", "updated_at"])
    return campaign


def mark_failed(campaign):
    """Finance confirmed a missed campaign (finance.refund_failed_campaign)."""
    transition(campaign, S.FAILED)
    campaign.closed_at = campaign.closed_at or timezone.now()
    campaign.save(update_fields=["status", "closed_at", "updated_at"])
    return campaign


CLOSING_WINDOW_HOURS = 24


def close_due_campaigns(now=None):
    """Beat job. live -> closing in the final 24h. At the deadline: reached MOQ
    -> target_met; otherwise stay in `closing` with closed_at set, money still
    held, until Finance runs fail-and-refund (decision: Finance confirms).
    target_met campaigns that kept selling stop at the deadline too."""
    from django.db import transaction

    from apps.platform.services import record_audit
    now = now or timezone.now()
    moved = {"closing": 0, "target_met": 0, "awaiting_finance": 0, "stopped_selling": 0}
    soon = now + timedelta(hours=CLOSING_WINDOW_HOURS)
    for c in Campaign.objects.filter(status=S.LIVE, deadline__lte=soon, deadline__gt=now):
        with transaction.atomic():
            c = Campaign.objects.select_for_update().get(id=c.id)
            if c.status == S.LIVE:
                transition(c, S.CLOSING)
                c.save(update_fields=["status", "updated_at"])
                moved["closing"] += 1
                from apps.common.outbox import emit
                emit("campaign.t_minus_24h", {"campaign": c.code})
                from .hooks import on_closing
                on_closing(c)
    for c in Campaign.objects.filter(status__in=[S.LIVE, S.CLOSING, S.TARGET_MET],
                                     deadline__lte=now, closed_at__isnull=True):
        with transaction.atomic():
            c = Campaign.objects.select_for_update().get(id=c.id)
            if c.closed_at:
                continue
            c.closed_at = now
            fields = ["closed_at", "updated_at"]
            if c.status == S.TARGET_MET:
                moved["stopped_selling"] += 1
            elif c.moq_target and c.committed_units >= c.moq_target:
                transition(c, S.TARGET_MET)
                fields.append("status")
                moved["target_met"] += 1
                from .hooks import on_target_met
                on_target_met(c, via="closing_job")
            else:
                if c.status == S.LIVE:
                    transition(c, S.CLOSING)
                    fields.append("status")
                moved["awaiting_finance"] += 1
                from .hooks import on_deadline_missed
                on_deadline_missed(c)
                record_audit("campaign_deadline_missed", actor=None, target_type="campaign",
                             target_ref=c.code, target_id=c.id,
                             metadata={"committed": c.committed_units, "moq": c.moq_target})
            c.save(update_fields=fields)
    return moved


def generate_campaign_code():
    """Best-effort human code like '2041'. Uniqueness is enforced by the DB;
    the create view retries on the rare collision. A DB sequence replaces this later."""
    from .models import Campaign
    return str(2001 + Campaign.objects.count())


# =========================================================================
# Ops-console metrics (list aggregates, per-campaign stats, dashboard summary)
# =========================================================================
from datetime import timedelta  # noqa: E402

from django.conf import settings as _settings  # noqa: E402
from django.db.models import (  # noqa: E402
    Case,
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    FloatField,
    IntegerField,
    OuterRef,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce  # noqa: E402
from django.utils.text import slugify  # noqa: E402

_CLOSED_STATES = (S.TARGET_MET, S.FAILED, S.CANCELLED)
_ACTIVE_STATES = (S.LIVE, S.CLOSING)


def annotate_campaign_metrics(qs):
    """Attach held_ghs, participants_count, and a progress ratio for list/order."""
    from apps.orders.models import Order
    held = Order.objects.filter(campaign=OuterRef("pk"), escrow_state="held")
    held_sum = held.values("campaign").annotate(s=Sum("total_amount")).values("s")
    held_ppl = held.values("campaign").annotate(
        n=Count("customer", distinct=True)).values("n")
    from apps.fulfillment.models import PurchaseOrder
    po = PurchaseOrder.objects.filter(campaign=OuterRef("pk")).order_by("created_at")
    return qs.annotate(
        purchase_order_id=Subquery(po.values("id")[:1]),
        po_code=Subquery(po.values("code")[:1]),
        held_ghs=Coalesce(
            Subquery(held_sum, output_field=DecimalField(max_digits=14, decimal_places=2)),
            Value(Decimal("0.00"),
                  output_field=DecimalField(max_digits=14, decimal_places=2))),
        participants_count=Coalesce(
            Subquery(held_ppl, output_field=IntegerField()),
            Value(0, output_field=IntegerField())),
        progress_ratio=Case(
            When(moq_target=0, then=Value(0.0)),
            default=ExpressionWrapper(F("committed_units") * 1.0 / F("moq_target"),
                                      output_field=FloatField()),
            output_field=FloatField()),
    )


def current_tier_for(campaign, tiers=None):
    """The active price tier at the current committed_units (highest tier whose
    min_quantity threshold has been reached)."""
    if tiers is None:
        tiers = list(campaign.tiers.all())
    active = sorted((t for t in tiers if t.is_active), key=lambda t: t.sequence)
    if not active:
        return None
    chosen = active[0]
    for t in active:
        if campaign.committed_units >= (t.min_quantity or 0):
            chosen = t
        else:
            break
    return chosen


def share_url(campaign):
    base = _settings.PUBLIC_SHOP_URL.rstrip("/")
    slug = slugify(campaign.product.title)[:40] if campaign.product_id else ""
    return f"{base}/c/{campaign.code}-{slug}".rstrip("-")


def _projected_units_at_close(campaign, held):
    """Trailing 7-day commitment rate x days remaining + current committed."""
    now = timezone.now()
    if campaign.status in _CLOSED_STATES or campaign.deadline <= now:
        return campaign.committed_units
    since = now - timedelta(days=7)
    recent = held.filter(created_at__gte=since).aggregate(u=Sum("quantity"))["u"] or 0
    rate = recent / 7.0
    days_left = max(0.0, (campaign.deadline - now).total_seconds() / 86400.0)
    return int(round(campaign.committed_units + rate * days_left))


def campaign_stats(campaign):
    from apps.orders.models import Order
    held = Order.objects.filter(campaign=campaign, escrow_state="held")
    participants = held.values("customer").distinct().count()
    units = held.aggregate(u=Sum("quantity"))["u"] or 0
    held_ghs = held.aggregate(s=Sum("total_amount"))["s"] or Decimal("0.00")
    avg = (Decimal(units) / participants) if participants else Decimal("0")

    # tier distribution (units per the tier locked on each order)
    tmap = {r["chosen_tier"]: r["units"]
            for r in held.values("chosen_tier").annotate(units=Sum("quantity"))}
    tiers = [{"tier_id": str(t.id), "sequence": t.sequence,
              "unit_price_ghs": str(t.unit_price_ghs), "units": tmap.get(t.id, 0)}
             for t in campaign.tiers.filter(is_active=True).order_by("sequence")]

    # blended margin: goods revenue (price x qty, excl delivery + VAT) vs landed cost
    goods_rev = held.aggregate(
        r=Sum(ExpressionWrapper(
            F("unit_price_locked") * F("quantity"),
            output_field=DecimalField(max_digits=16, decimal_places=2))))["r"] or Decimal("0")
    cogs = (campaign.landed_cost_ghs or Decimal("0")) * units
    margin_pct = ((goods_rev - cogs) / goods_rev * 100) if goods_rev else Decimal("0")

    # 14-day commitments window ending at whichever comes first: the close
    # date or today + 6 days. Keeps history visible for freshly-published
    # campaigns while leaving a little forecast headroom.
    now = timezone.now()
    end = min(campaign.deadline, now + timedelta(days=6))
    start = end - timedelta(days=13)
    per_day = {r["d"].date().isoformat() if hasattr(r["d"], "date") else str(r["d"]): r["u"]
               for r in held.filter(created_at__date__gte=start.date(),
                                     created_at__date__lte=end.date())
               .values("created_at__date").annotate(u=Sum("quantity"), d=F("created_at__date"))}
    daily = []
    for i in range(14):
        day = (start + timedelta(days=i)).date().isoformat()
        daily.append({"date": day, "units": per_day.get(day, 0)})

    latest = [{"customer_name": o.customer.full_name, "units": o.quantity,
               "created_at": o.created_at.isoformat()}
              for o in held.select_related("customer").order_by("-created_at")[:8]]

    return {
        "participants": participants,
        "avg_units_per_buyer": str(avg.quantize(Decimal("0.01"))),
        "held_ghs": str(held_ghs),
        "projected_units_at_close": _projected_units_at_close(campaign, held),
        "blended_margin_pct": str(margin_pct.quantize(Decimal("0.1"))),
        "tiers": tiers,
        "daily_commitments": daily,
        "latest": latest,
    }


def dashboard_summary(include_finance=True):
    from apps.finance.models import Refund
    from apps.orders.models import Order
    qs = Campaign.objects.all()
    now = timezone.now()
    live = qs.filter(status=S.LIVE).count()
    closing_24h = qs.filter(status__in=_ACTIVE_STATES,
                            deadline__gt=now, deadline__lte=now + timedelta(hours=24)).count()
    near = (qs.filter(status__in=_ACTIVE_STATES, moq_target__gt=0,
                      committed_units__lt=F("moq_target"))
            .annotate(ratio=ExpressionWrapper(F("committed_units") * 1.0 / F("moq_target"),
                                              output_field=FloatField()))
            .filter(ratio__gte=0.8).count())
    funds_held = (Order.objects.filter(escrow_state="held")
                  .aggregate(s=Sum("total_amount"))["s"] or Decimal("0.00"))
    refund_liab = (Refund.objects.filter(status__in=["queued", "processing"])
                   .aggregate(s=Sum("amount"))["s"] or Decimal("0.00"))
    return {"live": live, "near_moq": near, "closing_24h": closing_24h,
            "funds_held_ghs": str(funds_held) if include_finance else None,
            "refund_liability_ghs": str(refund_liab) if include_finance else None}


# =========================================================================
# Messaging: nudge participants, launch broadcast, category audience
# =========================================================================
def _participant_ids(campaign):
    from apps.orders.models import Order
    return list(Order.objects.filter(campaign=campaign, escrow_state="held")
                .values_list("customer", flat=True).distinct())


def category_audience_ids(category_id):
    """Distinct customers who have ordered in a category (None => whole base)."""
    from apps.orders.models import Order
    if not category_id:
        return None
    return list(Order.objects.filter(campaign__category_id=category_id)
                .values_list("customer", flat=True).distinct())


NUDGE_AUDIENCES = ("participants", "saved", "category_list")


def audience_ids(campaign, audience):
    """Customer ids for a nudge audience."""
    if audience == "participants":
        return _participant_ids(campaign)
    if audience == "saved":
        from apps.engagement.models import SavedCampaign
        return list(SavedCampaign.objects.filter(campaign=campaign)
                    .values_list("customer_id", flat=True).distinct())
    if audience == "category_list":
        ids = category_audience_ids(campaign.category_id)
        return ids if ids is not None else []
    raise ValidationError({"audience": f"Unknown audience '{audience}'."})


def audience_rows(campaign):
    """Rows for the nudge composer's audience picker."""
    participants = set(_participant_ids(campaign))
    rows = [{"key": "participants", "label": "Committed buyers",
             "size": len(participants), "sendable": True},
            {"key": "viewed_not_joined", "label": "Viewed, didn't join", "size": 0,
             "sendable": False,
             "reason": "Campaign view tracking isn't recorded yet."},
            {"key": "saved", "label": "Saved it",
             "size": len(set(audience_ids(campaign, "saved")) - participants),
             "sendable": True},
            {"key": "category_list",
             "label": f"{campaign.category.name} buyers" if campaign.category_id
             else "Category list",
             "size": len(set(audience_ids(campaign, "category_list"))),
             "sendable": True}]
    return rows


def _nudge_hash(key):
    import hashlib
    return hashlib.sha1(str(key).encode()).hexdigest()[:16]


def nudge_participants(campaign, channels, actor, idempotency_key=None,
                       cooldown_minutes=360, body=None, customer_ids=None, send_at=None,
                       audience="participants"):
    """Queue a reminder to a campaign audience (default: committed buyers).

    body          - edited message text (defaults to "Reminder: <title>").
    customer_ids  - "Message selected": only these customers (must be in the
                    audience). Selected sends skip the campaign cooldown.
    send_at       - schedule for later; rows stay queued until then.
    Idempotent per Idempotency-Key; a full-audience send is refused inside the
    cooldown window."""
    from apps.accounts.models import Customer
    from apps.notifications import engine
    from apps.notifications.models import MessageTemplate, Notification, NotificationChannelConfig
    from apps.platform.services import record_audit
    now = timezone.now()
    prefix = f"nudge:{campaign.id}:"
    selected = bool(customer_ids)
    key_h = _nudge_hash(idempotency_key) if idempotency_key else None
    recent = (Notification.objects.filter(dedupe_key__startswith=prefix)
              .order_by("-created_at").first())
    replay = bool(key_h and recent and f":{key_h}:" in recent.dedupe_key)
    if (not selected and recent and not replay
            and (now - recent.created_at) < timedelta(minutes=cooldown_minutes)):
        raise ValidationError({"code": "nudge_cooldown",
                               "detail": "This campaign was nudged recently; try later."})
    if send_at is not None and send_at <= now:
        send_at = None
    key_h = key_h or _nudge_hash(now.strftime("%Y%m%d%H%M%S%f"))

    ids = set(audience_ids(campaign, audience))
    if selected:
        wanted = {str(i) for i in customer_ids}
        ids = {i for i in ids if str(i) in wanted}
        if not ids:
            raise ValidationError(
                {"customer_ids": "None of the selected customers are in this audience."})
    text = (body or "").strip() or f"Reminder: {campaign.title}"
    tmpl = MessageTemplate.objects.filter(key="campaign_nudge").first()
    active = {c.channel for c in NotificationChannelConfig.objects.filter(is_active=True)}
    customers = Customer.objects.filter(id__in=list(ids))
    queued = {ch: 0 for ch in channels}
    for c in customers:
        for ch in channels:
            if ch not in active or not engine._to_address(c, ch):
                continue
            # marketing to non-buyers on WhatsApp only with recorded opt-in
            if (ch == "whatsapp" and audience != "participants"
                    and not c.marketing_whatsapp_opt_in):
                continue
            _, created = Notification.objects.get_or_create(
                dedupe_key=f"{prefix}{key_h}:{ch}:{c.id}",
                defaults={"recipient": c, "template": tmpl, "channel": ch,
                          "body": text, "status": "queued", "scheduled_for": send_at,
                          "related_campaign_id": campaign.id})
            queued[ch] += int(created)
    record_audit("campaign_nudge", actor=actor, target_type="campaign",
                 target_ref=campaign.code,
                 metadata={"queued": queued, "audience": audience, "selected": selected,
                           "scheduled_for": send_at.isoformat() if send_at else None})
    return {"queued": queued, "scheduled_for": send_at.isoformat() if send_at else None}


def nudge_test(campaign, *, channel, body, staff):
    """Send the draft nudge to the signed-in staff member only (no cooldown)."""
    from apps.notifications import providers
    text = (body or "").strip() or f"Reminder: {campaign.title}"
    if channel == "email":
        to = staff.email
    elif channel in ("sms", "whatsapp"):
        to = staff.phone_2fa
    else:
        raise ValidationError({"channel": "Test sends support sms, whatsapp or email."})
    if not to:
        raise ValidationError({"channel": "Add a 2FA phone to your account to test "
                                          "SMS/WhatsApp."})
    ok, _pid = providers.send(channel, to=to, subject=f"[TEST] {campaign.title}",
                              body=f"[TEST] {text}")
    return {"status": "sent" if ok else "failed", "channel": channel, "to": to}


def launch_broadcast(campaign, notify, actor=None):
    """Reach counts for a publish-time broadcast (delivery is async via the
    notification worker). notify = {whatsapp_list_id?, push, sms}."""
    from apps.accounts.models import Customer
    from apps.platform.services import record_audit
    ids = category_audience_ids(campaign.category_id)
    base = Customer.objects.filter(id__in=ids) if ids is not None else Customer.objects.all()
    n = base.count()
    counts = {
        "whatsapp": n if notify.get("whatsapp_list_id") else 0,
        "push": n if notify.get("push") else 0,
        "sms": n if notify.get("sms") else 0,
    }
    if any(counts.values()):
        record_audit("campaign_broadcast", actor=actor, target_type="campaign",
                     target_ref=campaign.code, metadata={"broadcast": counts})
    return counts


def render_flier_png(campaign):
    """A shareable portrait PNG flier (title, live price, MOQ progress, deadline,
    share link). Text-only so it needs no remote image fetch. Requires DejaVu
    fonts (fonts-dejavu-core); falls back to the bitmap font if absent."""
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    W, H = 1080, 1350
    TEAL, WHITE, LIGHT, TRACK = (15, 118, 110), (255, 255, 255), (178, 223, 219), (6, 78, 74)
    img = Image.new("RGB", (W, H), TEAL)
    d = ImageDraw.Draw(img)

    def font(sz, bold=True):
        base = "/usr/share/fonts/truetype/dejavu/"
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        try:
            return ImageFont.truetype(base + name, sz)
        except OSError:
            return ImageFont.load_default()

    def wrap(text, fnt, max_w):
        words, lines, cur = text.split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if d.textlength(trial, font=fnt) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines[:3]

    M = 80
    d.text((M, 70), "ekatostore", font=font(40), fill=LIGHT)
    y = 180
    for line in wrap(campaign.title, font(76), W - 2 * M):
        d.text((M, y), line, font=font(76), fill=WHITE)
        y += 92

    tier = current_tier_for(campaign, list(campaign.tiers.all()))
    if not tier:
        tier = campaign.tiers.order_by("sequence").first()
    if tier:
        y += 40
        d.text((M, y), "Group price", font=font(38, bold=False), fill=LIGHT)
        y += 56
        d.text((M, y), f"GHS {tier.unit_price_ghs:,.0f} / unit", font=font(96), fill=WHITE)
        y += 130

    # MOQ progress bar
    pct = min(1.0, campaign.committed_units / campaign.moq_target) if campaign.moq_target else 0.0
    y += 40
    d.text((M, y), f"{campaign.committed_units} / {campaign.moq_target} committed",
           font=font(44), fill=WHITE)
    y += 70
    bar_w = W - 2 * M
    d.rounded_rectangle([M, y, M + bar_w, y + 40], radius=20, fill=TRACK)
    if pct > 0:
        d.rounded_rectangle([M, y, M + int(bar_w * pct), y + 40], radius=20, fill=WHITE)
    y += 110

    dl = timezone.localtime(campaign.deadline).strftime("%d %b %Y")
    d.text((M, y), f"Closes {dl}", font=font(44), fill=LIGHT)

    d.text((M, H - 120), share_url(campaign), font=font(34, bold=False), fill=WHITE)

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
