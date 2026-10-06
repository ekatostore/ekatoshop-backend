"""
Storefront read model: the public figures on shop campaigns (current tier,
retail price, buyers, estimated delivery, fulfilment timeline), browse filters,
search, facets and the Buyers tab. No supplier names, PO codes or costs (D2).
"""
import difflib
import re
import uuid
from datetime import timedelta

from django.db.models import (
    Case,
    Count,
    DecimalField,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    TextField,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from .enums import CampaignStatus as S

VISIBLE = [S.LIVE, S.CLOSING, S.TARGET_MET]
TRANSIT_DAYS = (21, 35)        # sea freight + customs + last mile, until settings say otherwise
FAILURE_PUBLIC = {"moq_too_high": "Not enough buyers joined in time",
                  "window_too_short": "Not enough buyers joined in time",
                  "price_above_retail": "Closed without enough buyers", "other": "Closed",
                  "": "Missed its minimum order"}


# ------------------------------------------------------------------ annotations
def annotate(qs):
    from apps.orders.models import Order

    from .models import CampaignTier
    band = (CampaignTier.objects.filter(campaign=OuterRef("pk"), is_active=True)
            .filter(Q(min_quantity__isnull=True) | Q(min_quantity__lte=OuterRef("committed_units")))
            .filter(Q(max_quantity__isnull=True) | Q(max_quantity__gte=OuterRef("committed_units")))
            .order_by("sequence"))
    buyers = (Order.objects.filter(campaign=OuterRef("pk"),
                                   escrow_state__in=["held", "released"])
              .order_by().values("campaign").annotate(n=Count("customer", distinct=True))
              .values("n"))
    return qs.annotate(
        current_price=Subquery(band.values("unit_price_ghs")[:1],
                               output_field=DecimalField(max_digits=14, decimal_places=2)),
        buyers_count=Coalesce(Subquery(buyers, output_field=IntegerField()), 0),
        units_to_go=Case(When(committed_units__gte=F("moq_target"), then=Value(0)),
                         default=F("moq_target") - F("committed_units"),
                         output_field=IntegerField()))


# ------------------------------------------------------------------ figures
def estimated_delivery(c):
    """{from, to} dates: the shipment ETA if one exists, else deadline (or MOQ date)
    + supplier lead time + transit."""
    from apps.fulfillment.models import PurchaseOrder, Shipment
    po = PurchaseOrder.objects.filter(campaign=c).first()
    if po:
        ship = Shipment.objects.filter(lines__purchase_order=po).order_by("-created_at").first()
        if ship:
            eta = (ship.stage_estimates or {}).get("delivered") or (ship.eta.isoformat()
                                                                   if ship.eta else None)
            if eta:
                from datetime import date
                d = date.fromisoformat(str(eta)[:10])
                return {"from": (d - timedelta(days=3)).isoformat(),
                        "to": (d + timedelta(days=4)).isoformat()}
    start = (c.target_met_at or max(c.deadline, timezone.now())).date()
    sup = c.supplier
    lo = (sup.lead_time_min or 14) + TRANSIT_DAYS[0]
    hi = (sup.lead_time_max or sup.lead_time_min or 21) + TRANSIT_DAYS[1]
    return {"from": (start + timedelta(days=lo)).isoformat(),
            "to": (start + timedelta(days=hi)).isoformat()}


def timeline(c):
    """MOQ reached -> Supplier order placed -> In production -> Customs -> Delivered."""
    if not (c.target_met_at or c.status == S.TARGET_MET):
        return []
    from apps.fulfillment.models import PurchaseOrder, Shipment
    po = PurchaseOrder.objects.filter(campaign=c).first()
    ship = (Shipment.objects.filter(lines__purchase_order=po).order_by("-created_at").first()
            if po else None)
    est = (ship.stage_estimates or {}) if ship else {}
    ed = estimated_delivery(c)
    stage_i = {s: i for i, s in enumerate(["dispatched", "in_transit", "customs", "warehouse",
                                           "out_for_delivery", "delivered"])}
    cur = stage_i.get(ship.current_stage, -1) if ship else -1
    in_prod = po is not None and po.stage in ("in_production", "shipped", "received")
    steps = [
        ("moq", "MOQ reached", c.target_met_at, True),
        ("supplier_order", "Supplier order placed", po.issued_at if po else None, po is not None),
        ("production", "In production", est.get("dispatched") or
         ((po.deposit_confirmed_at + timedelta(days=14)) if po and po.deposit_confirmed_at else None),
         in_prod or cur >= 0),
        ("customs", "Customs, Tema", est.get("customs"), cur >= stage_i["customs"]),
        ("delivered", "Delivered", est.get("delivered") or ed["to"], cur >= stage_i["delivered"]),
    ]
    out, current_set = [], False
    for key, label, date, done in steps:
        state = "done" if done else ("current" if not current_set else "upcoming")
        if state == "current":
            current_set = True
        d = date.isoformat() if hasattr(date, "isoformat") else date
        out.append({"stage": key, "label": label, "date": d[:10] if d else None,
                    "estimated": not done, "state": state})
    return out


# ------------------------------------------------------------------ browse
def validate_params(params):
    """400 on values the public contract doesn't allow (e.g. status=draft)."""
    from decimal import Decimal, InvalidOperation

    from rest_framework.exceptions import ValidationError
    errors = {}
    allowed_status = {s.value for s in VISIBLE}
    if params.get("include_closed") in ("true", "1"):
        allowed_status.add(S.FAILED.value)
    if params.get("status") and params["status"] not in allowed_status:
        errors["status"] = [f"Use one of: {', '.join(sorted(allowed_status))}."]
    if params.get("status_group") and params["status_group"] not in (
            "near_moq", "closing_24h", "target_met", "just_launched"):
        errors["status_group"] = ["Use near_moq, closing_24h, target_met or just_launched."]
    for k in ("price_min", "price_max"):
        if params.get(k):
            try:
                Decimal(params[k])
            except InvalidOperation:
                errors[k] = ["Must be a number."]
    if params.get("delivery_within_days") and not params["delivery_within_days"].isdigit():
        errors["delivery_within_days"] = ["Must be a whole number of days."]
    if params.get("category"):
        try:
            uuid.UUID(params["category"])
        except ValueError:
            errors["category"] = ["Must be a category id."]
    if errors:
        raise ValidationError(errors)


def descendant_ids(category_id):
    from apps.catalog.models import Category
    ids, frontier = {category_id}, [category_id]
    while frontier:
        kids = list(Category.objects.filter(parent_id__in=frontier).values_list("id", flat=True))
        frontier = [k for k in kids if k not in ids]
        ids.update(frontier)
    return ids


def base_queryset(params):
    from .models import Campaign
    statuses = list(VISIBLE)
    qs = Campaign.objects.filter(status__in=statuses)
    if params.get("include_closed") in ("true", "1"):
        recent = timezone.now() - timedelta(days=30)
        qs = Campaign.objects.filter(Q(status__in=statuses)
                                     | Q(status=S.FAILED, closed_at__gte=recent))
    return annotate(qs.select_related("product", "category", "supplier")
                    .prefetch_related("tiers", "images"))


def apply_filters(qs, params, *, skip=()):
    """Every browse filter; `skip` leaves some out (for facet counts)."""
    now = timezone.now()
    if "category" not in skip and params.get("category"):
        qs = qs.filter(category_id__in=descendant_ids(params["category"]))
    if "status" not in skip and params.get("status"):
        qs = qs.filter(status=params["status"])
    g = params.get("status_group")
    if "status_group" not in skip and g:
        qs = qs.annotate(_p5=F("committed_units") * 5).filter(**{
            "near_moq": {"status__in": [S.LIVE, S.CLOSING], "_p5__gte": F("moq_target") * 4,
                         "committed_units__lt": F("moq_target")},
            "closing_24h": {"status__in": [S.LIVE, S.CLOSING], "deadline__lte":
                            now + timedelta(hours=24), "deadline__gt": now},
            "target_met": {"status": S.TARGET_MET},
            "just_launched": {"published_at__gte": now - timedelta(hours=72)},
        }.get(g, {"pk__in": []}))
    if "price" not in skip:
        if params.get("price_min"):
            qs = qs.filter(current_price__gte=params["price_min"])
        if params.get("price_max"):
            qs = qs.filter(current_price__lte=params["price_max"])
    if "delivery" not in skip and params.get("delivery_within_days"):
        limit = (now + timedelta(days=int(params["delivery_within_days"]))).date().isoformat()
        ok = [c.id for c in qs if estimated_delivery(c)["to"] <= limit]
        qs = qs.filter(id__in=ok)
    q = (params.get("search") or params.get("q") or "").strip()
    if "search" not in skip and q:
        qs = qs.annotate(_specs=Cast("product__specs", TextField()))
        words = search_words(q)
        cond = Q()
        for w in words:                      # every word must match somewhere (any order)
            cond &= _word_q(w)
        qs = qs.filter((cond if words else Q(pk__in=[])) | Q(code__iexact=q))
    return qs


def apply_ordering(qs, params):
    o = params.get("ordering") or ""
    q = (params.get("search") or params.get("q") or "").strip()
    if o in ("closest_to_moq", "-closest_to_moq"):
        return qs.order_by("units_to_go", "deadline", "id")
    if o == "relevance" or (q and not o):
        return qs.annotate(_rank=Case(
            When(title__icontains=q, then=Value(3)), When(product__title__icontains=q,
                                                          then=Value(2)),
            default=Value(1), output_field=IntegerField())).order_by("-_rank", "deadline", "id")
    allowed = {"deadline", "committed_units", "created_at", "current_price", "published_at"}
    if o.lstrip("-") in allowed:
        return qs.order_by(o, "id")
    return qs.order_by("-created_at", "id")


def facets(params):
    base = base_queryset(params)
    groups = {}
    for g in ("near_moq", "closing_24h", "target_met", "just_launched"):
        groups[g] = apply_filters(base, {**params, "status_group": g}, skip=("status",)).count()
    by_cat = {}
    for row in (apply_filters(base, params, skip=("category",)).values("category_id")
                .annotate(n=Count("id"))):
        by_cat[str(row["category_id"])] = row["n"]
    # roll counts up to parents
    from apps.catalog.models import Category
    parents = dict(Category.objects.values_list("id", "parent_id"))
    rolled = dict(by_cat)
    for cid, n in by_cat.items():
        p = parents.get(uuid.UUID(cid))
        while p:
            rolled[str(p)] = rolled.get(str(p), 0) + n
            p = parents.get(p)
    prices = [c.current_price for c in apply_filters(base, params, skip=("price",))
              if c.current_price is not None]
    return {"total": apply_filters(base, params).count(), "status_groups": groups,
            "categories": rolled,
            "price": {"min": str(min(prices)) if prices else None,
                      "max": str(max(prices)) if prices else None}}


def buyers(c, limit=50):
    from apps.orders.models import Order
    rows = (Order.objects.filter(campaign=c, escrow_state__in=["held", "released"],
                                 customer__show_in_buyer_lists=True)
            .select_related("customer").order_by("-created_at")[:limit])
    out = []
    for o in rows:
        parts = (o.customer.full_name or "").split()
        name = (f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else (parts[0] if parts
                                                                        else "A buyer"))
        region = (o.ship_to_snapshot or {}).get("region") or None
        out.append({"display_name": name, "units": o.quantity, "joined_at": o.created_at,
                    "region": region})
    return out


# ---------------------------------------------------------------- smarter search
# Words people in Ghana actually type. Each group means the same thing; a search
# for any of them finds all. Short ones (<= 3 letters) only match whole words, so
# "ac" doesn't match "macbook" and "tv" doesn't match "tvs-tray".
SYNONYMS = [
    ["fridge", "refrigerator", "fridges", "refrigerators"],
    ["freezer", "deep freezer", "chest freezer"],
    ["aircon", "air conditioner", "air conditioning", "ac", "a/c", "split unit"],
    ["phone", "mobile", "smartphone", "cellphone", "handset", "mobile phone"],
    ["laptop", "notebook"],
    ["tv", "television", "telly", "smart tv"],
    ["washing machine", "washer"],
    ["generator", "gen", "genset"],
    ["earphones", "earbuds", "headphones", "airpods", "headset"],
    ["power bank", "powerbank"],
    ["cooker", "gas cooker", "stove"],
    ["speaker", "sound system", "bluetooth speaker"],
    ["charger", "adapter", "adaptor"],
    ["tablet", "tab", "ipad"],
    ["iron", "pressing iron"],
    ["blender", "mixer", "juicer"],
    ["solar", "solar panel", "solar system"],
    ["microwave", "microwave oven"],
]
_GROUP = {}
for _g in SYNONYMS:
    for _w in _g:
        _GROUP[_w] = _g


def search_words(q):
    """Lower-case words, in order; tiny filler words dropped."""
    return [w for w in re.findall(r"[\w/'-]+", (q or "").lower()) if len(w) >= 2 or w.isdigit()]


def variants(word):
    """The word, its singular, and everything it means (synonym group)."""
    out = {word}
    if len(word) > 3 and word.endswith("s"):
        out.add(word[:-1])
    for w in list(out):
        out.update(_GROUP.get(w, ()))
    return out


def _field_q(v):
    if len(v) <= 3 and re.fullmatch(r"[a-z0-9/]+", v):
        from django.db import connection
        # Whole words only. PostgreSQL: \m...\M; SQLite (local dev) uses Python's re: \b.
        start, end = (r"\m", r"\M") if connection.vendor == "postgresql" else (r"\b", r"\b")
        rx = f"{start}{re.escape(v)}{end}"
        return (Q(title__iregex=rx) | Q(product__title__iregex=rx)
                | Q(category__name__iregex=rx) | Q(_specs__iregex=rx))
    return (Q(title__icontains=v) | Q(product__title__icontains=v)
            | Q(category__name__icontains=v) | Q(_specs__icontains=v))


def _word_q(word):
    cond = Q()
    for v in variants(word):
        cond |= _field_q(v)
    return cond


def _vocab():
    """Words from what's on the shop now (titles, products, categories), cached 10 min."""
    from django.core.cache import cache

    from .models import Campaign
    words = cache.get("shop:search_vocab")
    if words is None:
        rows = (Campaign.objects.filter(status__in=[S.LIVE, S.CLOSING, S.TARGET_MET])
                .values_list("title", "product__title", "category__name"))
        words = sorted({w for row in rows for text in row if text
                        for w in re.findall(r"[a-z]{3,}", text.lower())} | set(_GROUP))
        cache.set("shop:search_vocab", words, 600)
    return words


def correct_query(q):
    """Fix likely typos ("refrigirator" -> "refrigerator"); None if nothing changed."""
    vocab = _vocab()
    known = set(vocab)
    out, changed = [], False
    for w in search_words(q):
        if w in known or variants(w) & known or w.isdigit() or len(w) < 4:
            out.append(w)
            continue
        close = difflib.get_close_matches(w, vocab, n=1, cutoff=0.75)
        if close and close[0] != w:
            out.append(close[0])
            changed = True
        else:
            out.append(w)
    return " ".join(out) if changed else None


def resolve_search(params):
    """(params, corrected): when a search finds nothing, retry with typos fixed.
    `corrected` is the query actually used (for "Showing results for ...")."""
    key = "search" if params.get("search") else "q"
    q = (params.get(key) or "").strip()
    if not q or apply_filters(base_queryset(params), params).exists():
        return params, None
    fixed = correct_query(q)
    if not fixed:
        return params, None
    new = params.copy()
    new[key] = fixed
    return (new, fixed) if apply_filters(base_queryset(new), new).exists() else (params, None)
