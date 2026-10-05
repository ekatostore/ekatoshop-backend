"""Product-request demand: grouping, counts, the 5-requests alert, expiry."""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

KEEP_DAYS = 90
ALERT_AT = 5


def _norm(text):
    return " ".join((text or "").lower().split())


def head(req):
    return req.group or req


def people_asking(req):
    """Requests in the same demand group (merged by staff), else identical text."""
    from .models import ProductRequest
    h = head(req)
    grouped = ProductRequest.objects.filter(Q(id=h.id) | Q(group=h)).exclude(status="closed")
    n = grouped.count()
    if n <= 1:
        n = ProductRequest.objects.filter(product_text__iexact=req.product_text.strip()) \
            .exclude(status="closed").count()
    return max(n, 1)


def auto_group(req):
    """Join an existing open group asking for exactly the same thing (case and
    spacing ignored). Staff still merge near-duplicates by hand."""
    from .models import ProductRequest
    if req.group_id:
        return req
    text = _norm(req.product_text)
    if not text:
        return req
    heads = (ProductRequest.objects.filter(group__isnull=True).exclude(pk=req.pk)
             .exclude(status="closed").order_by("created_at"))
    match = next((h for h in heads.filter(product_text__iexact=req.product_text.strip())), None)
    if match is None:
        match = next((h for h in heads.filter(product_text__icontains=text.split(" ")[0])[:200]
                      if _norm(h.product_text) == text), None)
    if match is None:
        return req
    fields = {"group": match}
    if match.campaign_id:                       # a group buy is already open for it
        fields.update(campaign=match.campaign, status=match.status)
    ProductRequest.objects.filter(pk=req.pk).update(**fields)
    req.refresh_from_db()
    return req


def on_created(req):
    """Stamp the 90-day expiry, join a matching group; at 5 askers, tell staff
    (D4: no auto-campaign)."""
    from .models import ProductRequest
    ProductRequest.objects.filter(pk=req.pk).update(
        expires_at=req.created_at + timedelta(days=KEEP_DAYS))
    req = auto_group(req)
    n = people_asking(req)
    if n >= ALERT_AT:
        try:
            from apps.notifications import staff_alerts
            staff_alerts.emit("product_demand", title=f"{n} buyers want \"{req.product_text[:60]}\"",
                              body="Enough requests to consider sourcing it.", tone="info",
                              target_type="product_request", target_id=head(req).id,
                              target_ref=req.product_text[:64],
                              dedupe_key=f"product_demand:{_norm(req.product_text)[:90]}")
        except Exception:  # noqa: BLE001
            pass


def merge(target, sources):
    """Fold duplicate requests into `target`'s group."""
    from .models import ProductRequest
    h = head(target)
    ids = [s.id for s in sources if s.id != h.id]
    ProductRequest.objects.filter(Q(id__in=ids) | Q(group_id__in=ids)).update(group=h)
    return h


def expire_job():
    from .models import ProductRequest
    return ProductRequest.objects.filter(expires_at__lt=timezone.now()) \
        .exclude(status__in=["seeded", "closed"]).update(status="closed")



# ------------------------------------------------------------------ staff views
STATUS_LABELS = {"open": "New", "gauging": "Gauging demand", "no_supplier": "No supplier yet",
                 "seeded": "Campaign open", "closed": "Closed"}
ACTIVE = ("open", "gauging", "no_supplier")


def group_members(h):
    from .models import ProductRequest
    return list(ProductRequest.objects.filter(Q(id=h.id) | Q(group=h))
                .select_related("customer").order_by("created_at"))


def demand_row(h, members=None):
    """One demand group: the head plus everyone merged into it."""
    members = members if members is not None else group_members(h)
    prices = [m.willing_price for m in members if m.willing_price]
    variants = []
    for m in members:
        t = m.product_text.strip()
        if t and t.lower() not in {v.lower() for v in variants}:
            variants.append(t)
    photos = [m.photo_url for m in members if m.photo_url][:4]
    c = h.campaign
    return {
        "id": str(h.id), "product_text": h.product_text, "status": h.status,
        "status_label": STATUS_LABELS.get(h.status, h.status),
        "people": len(members), "customers": len({m.customer_id for m in members}),
        "total_quantity": sum(m.quantity or 1 for m in members),
        "price": {"avg": str(round(sum(prices) / len(prices), 2)) if prices else None,
                  "min": str(min(prices)) if prices else None,
                  "max": str(max(prices)) if prices else None, "count": len(prices)},
        "photos": photos, "link": next((m.link for m in members if m.link), None),
        "variants": variants[:5],
        "first_at": members[0].created_at if members else h.created_at,
        "last_at": max(m.created_at for m in members) if members else h.created_at,
        "expires_at": h.expires_at,
        "campaign": {"id": str(c.id), "code": c.code, "title": c.title, "status": c.status} if c else None,
    }


def demand_queryset(params):
    from django.db.models import Count, F, Max, Value
    from django.db.models.functions import Coalesce, Greatest
    from rest_framework.exceptions import ValidationError

    from .models import ProductRequest
    qs = ProductRequest.objects.filter(group__isnull=True).select_related("campaign")
    st = params.get("status") or "active"
    if st == "active":
        qs = qs.filter(status__in=ACTIVE)
    elif st in STATUS_LABELS:
        qs = qs.filter(status=st)
    elif st != "all":
        raise ValidationError({"status": ["Use active, open, gauging, no_supplier, seeded, closed or all."]})
    q = (params.get("search") or params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(product_text__icontains=q) | Q(members__product_text__icontains=q)).distinct()
    qs = qs.annotate(people=Count("members", distinct=True) + Value(1),
                     last_at=Greatest(F("created_at"), Coalesce(Max("members__created_at"), F("created_at"))))
    o = params.get("ordering", "people")
    if o == "recent":
        return qs.order_by("-last_at", "-created_at")
    if o == "oldest":
        return qs.order_by("created_at")
    return qs.order_by("-people", "-last_at")


def demand_counts():
    from django.db.models import Count

    from .models import ProductRequest
    rows = dict(ProductRequest.objects.filter(group__isnull=True).values_list("status")
                .annotate(n=Count("id")))
    out = {k: rows.get(k, 0) for k in STATUS_LABELS}
    out["active"] = sum(out[k] for k in ACTIVE)
    return out


def similar_heads(h, limit=8):
    """Other open groups sharing a meaningful word - merge candidates."""
    from .models import ProductRequest
    words = [w for w in _norm(h.product_text).replace("-", " ").split() if len(w) >= 4][:4]
    if not words:
        return []
    cond = Q()
    for w in words:
        cond |= Q(product_text__icontains=w)
    qs = (ProductRequest.objects.filter(group__isnull=True).exclude(pk=h.pk)
          .exclude(status="closed").filter(cond).order_by("-created_at")[:limit])
    return [demand_row(x) for x in qs]


def notify_requesters(h):
    """A group buy opened for this request: tell everyone who asked (in-app feed)."""
    from apps.notifications.models import FeedItem
    c = h.campaign
    if not c or c.status not in ("live", "closing"):
        return 0
    n = 0
    for m in group_members(h):
        _, made = FeedItem.objects.get_or_create(
            dedupe_key=f"request_open:{m.id}:{c.id}",
            defaults={"customer": m.customer, "kind": "new_campaign", "category": "campaigns",
                      "title": f"A group buy for “{m.product_text[:80]}” is open",
                      "body": f"{c.title} - join before the deadline.",
                      "link_type": "campaign", "link_id": c.id})
        n += int(made)
    return n


def link_campaign(request_id, campaign):
    """A campaign made from a request (draft or live): link the whole demand
    group and mark it "Campaign open", so it leaves the active queue (and the
    sidebar count) straight away. Buyers are told only once it goes live -
    notify_requesters does nothing for a draft; publish() calls
    notify_for_campaign. Returns False for an unknown request (never blocks
    creating the campaign)."""
    from django.core.exceptions import ValidationError as DjangoValidationError

    from .models import ProductRequest
    try:
        req = ProductRequest.objects.select_related("group").get(pk=request_id)
    except (ProductRequest.DoesNotExist, ValueError, DjangoValidationError):
        return False
    h = head(req)
    h.campaign = campaign
    h.status = "seeded"
    h.save(update_fields=["campaign", "status", "updated_at"])
    ProductRequest.objects.filter(group=h).update(status="seeded", campaign=campaign)
    notify_requesters(h)
    return True


def notify_for_campaign(campaign):
    """The campaign just went live: tell everyone whose request it came from (once each)."""
    from .models import ProductRequest
    return sum(notify_requesters(h) for h in ProductRequest.objects.filter(campaign=campaign, group__isnull=True))


def release_requests_of(campaign):
    """The campaign is being deleted: its requests go back to "Gauging demand"
    (the link itself is cleared by SET_NULL) instead of staying hidden as
    "Campaign open" with no campaign."""
    from .models import ProductRequest
    return ProductRequest.objects.filter(campaign=campaign, status="seeded").update(status="gauging")
