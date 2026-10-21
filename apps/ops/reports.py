"""
Analytics for the ops console - contract: "Reports API contract (analytics)".

  GET ops/reports/                 overview (tiles + kpis/funnel/top_categories)
  GET ops/reports/{slug}/          FunnelReport for one of SLUGS
  GET ops/reports/{slug}/export/   the same as CSV

Segments: channel/device come from checkout attribution (orders) and from the
storefront's funnel events; buyer=new means no paid order before the window
started. Campaign-cohort reports (time-to-moq, campaign-success) are
campaign-level, so segments don't narrow them.
"""
import csv
import io
import statistics
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.utils import timezone
from apps.common.spreadsheet import safe_cell

WINDOWS = {"30d": (30, "Last 30 days"), "90d": (90, "Last 90 days"),
           "12m": (365, "Last 12 months")}
SLUGS = {"conversion": "View → join conversion", "time-to-moq": "Time to MOQ",
         "campaign-success": "Campaign success", "categories": "Top categories",
         "refund-rate": "Refund rate"}
SEGMENT_VALUES = {"channel": {"whatsapp", "sms", "organic", "referral"},
                  "device": {"android", "ios", "web"}, "buyer": {"new", "repeat"},
                  "compare": {"previous", "last_year", "none"}}
FAILURE_LABELS = {"moq_too_high": "MOQ too high for demand",
                  "window_too_short": "Window too short",
                  "price_above_retail": "Price above local retail", "other": "Other",
                  "": "Not recorded"}
MINUS = "\u2212"


# --------------------------------------------------------------------------- params
class Params:
    def __init__(self, window="30d", channel=None, device=None, buyer=None,
                 compare="previous", now=None):
        if window not in WINDOWS:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"window": [f"Use one of: {', '.join(WINDOWS)}."]})
        self.window, self.channel, self.device, self.buyer = window, channel, device, buyer
        self.compare = compare or "previous"
        days, self.label = WINDOWS[window]
        self.days = days
        self.end = now or timezone.now()
        self.start = self.end - timedelta(days=days)

    def shifted(self):
        """The comparison window, or None."""
        if self.compare == "none":
            return None
        delta = timedelta(days=self.days if self.compare == "previous" else 365)
        other = Params(self.window, self.channel, self.device, self.buyer, "none",
                       now=self.end - delta)
        return other

    @property
    def compare_note(self):
        return {"previous": f"vs prev {self.window}", "last_year": "vs last year"}.get(
            self.compare, "")


def validate_query(qp):
    from rest_framework.exceptions import ValidationError
    errors = {}
    for k, ok in SEGMENT_VALUES.items():
        v = qp.get(k)
        if v and v not in ok:
            errors[k] = [f"Use one of: {', '.join(sorted(ok))}."]
    if qp.get("window") and qp["window"] not in WINDOWS:
        errors["window"] = [f"Use one of: {', '.join(WINDOWS)}."]
    if errors:
        raise ValidationError(errors)
    return Params(window=qp.get("window") or "30d", channel=qp.get("channel"),
                  device=qp.get("device"), buyer=qp.get("buyer"),
                  compare=qp.get("compare") or "previous")


# --------------------------------------------------------------------------- data
def _paid_orders(p, *, segment=True):
    """Orders with a successful payment, created in the window."""
    from apps.orders.models import Order, Payment
    ok = Payment.objects.filter(order=OuterRef("pk"), status="succeeded")
    qs = Order.objects.filter(Exists(ok), created_at__gte=p.start, created_at__lt=p.end)
    if not segment:
        return qs
    if p.channel:
        qs = qs.filter(source=p.channel)
    if p.device:
        qs = qs.filter(device=p.device)
    if p.buyer:
        before = Order.objects.filter(customer=OuterRef("customer"), created_at__lt=p.start,
                                      escrow_state__in=["held", "released", "refunded"])
        qs = qs.filter(Exists(before)) if p.buyer == "repeat" else qs.exclude(Exists(before))
    return qs


def _events(p):
    from apps.engagement.models import FunnelEvent
    from apps.orders.models import Order
    qs = FunnelEvent.objects.filter(created_at__gte=p.start, created_at__lt=p.end)
    if p.channel:
        qs = qs.filter(channel=p.channel)
    if p.device:
        qs = qs.filter(device=p.device)
    if p.buyer:
        before = Order.objects.filter(customer=OuterRef("customer"), created_at__lt=p.start,
                                      escrow_state__in=["held", "released", "refunded"])
        qs = (qs.filter(customer__isnull=False).filter(Exists(before)) if p.buyer == "repeat"
              else qs.exclude(Q(customer__isnull=False) & Q(Exists(before))))
    return qs


def _cohort(p):
    from apps.campaigns.models import Campaign
    return Campaign.objects.filter(published_at__gte=p.start, published_at__lt=p.end) \
        .select_related("product")


def _campaign_row(c, paid, rate):
    return {"id": str(c.id), "reference": c.code, "title": c.product.title if c.product_id
            else c.title, "paid": int(paid), "rate": round(float(rate), 4)}


def _progress(c):
    return min(1.0, c.committed_units / c.moq_target) if c.moq_target else 0.0


# --------------------------------------------------------------------------- steps
_STRIP = ("Campaign ", "Opened ", "Started ", "Reached ")


def _short(label):
    for pre in _STRIP:
        if label.startswith(pre):
            return label[len(pre):]
    return label


def _fmt_pt(pt):
    return f"{'+' if pt >= 0 else MINUS}{abs(pt):.1f} pt"


def build_steps(pairs, prev_pairs=None, *, with_drop=True):
    """pairs: [(label, count)] top first. prev_pairs: same labels, comparison window."""
    top = pairs[0][1] if pairs else 0
    steps, prev_counts = [], [c for _, c in (prev_pairs or [])]
    for i, (label, count) in enumerate(pairs):
        st = {"label": label, "count": int(count),
              "share": round(count / top, 4) if top else 0}
        if with_drop and i > 0:
            before = pairs[i - 1][1]
            if before:
                drop = 1 - count / before
                st["drop"] = round(drop, 4)
                if prev_pairs and i < len(prev_counts) and prev_counts[i - 1]:
                    prev_drop = 1 - prev_counts[i] / prev_counts[i - 1]
                    pt = (drop - prev_drop) * 100
                    st["dropDelta"] = _fmt_pt(pt)
                    st["dropWorse"] = pt > 0
                    st["_pt"] = pt
        steps.append(st)
    return steps


def biggest_drop(steps):
    """The step whose drop worsened most vs the comparison window; None if none did."""
    worst = max((s for s in steps if s.get("_pt", 0) > 0), key=lambda s: s["_pt"],
                default=None)
    if worst is None:
        return None
    i = steps.index(worst)
    return {"label": f"The {_short(steps[i - 1]['label']).lower()} → "
                     f"{_short(worst['label']).lower()} step",
            "note": f"loses {worst['drop'] * 100:.0f}% of buyers, {worst['dropDelta']} on "
                    f"the comparison window. Biggest worsening in the funnel."}


def _clean(steps):
    for s in steps:
        s.pop("_pt", None)
    return steps


# --------------------------------------------------------------------------- reports
def _conversion_pairs(p):
    ev = _events(p)

    def distinct(kind):
        return ev.filter(event=kind).values("visitor_key").distinct().count()
    return [("Campaign views", distinct("campaign_view")),
            ("Opened detail", distinct("detail_open")),
            ("Started join sheet", distinct("join_sheet_start")),
            ("Reached checkout", distinct("checkout_reached")),
            ("Paid", _paid_orders(p).count())]


def conversion(p):
    from apps.campaigns.models import Campaign
    views = dict(_events(p).filter(event="campaign_view").values("campaign")
                 .annotate(n=Count("visitor_key", distinct=True)).values_list("campaign", "n"))
    paid = dict(_paid_orders(p).values("campaign").annotate(n=Count("id"))
                .values_list("campaign", "n"))
    ids = set(views) | set(paid)
    camps = {c.id: c for c in Campaign.objects.filter(id__in=ids).select_related("product")}
    rows = [_campaign_row(camps[i], paid.get(i, 0),
                          (paid.get(i, 0) / views[i]) if views.get(i) else 0)
            for i in ids if i in camps]
    rows.sort(key=lambda r: (r["rate"], r["paid"]), reverse=True)
    return len(ids), _conversion_pairs, rows[:10]


def _milestones(cohort):
    """{campaign_id: {0.25: dt, 0.5: dt, 0.8: dt, 1.0: dt}} from payment times."""
    from apps.orders.models import Payment
    cohort = [c for c in cohort if c.moq_target]
    targets = {c.id: c.moq_target for c in cohort}
    pays = (Payment.objects.filter(order__campaign_id__in=list(targets), status="succeeded")
            .select_related("order").order_by("paid_at"))
    pays = list(pays)
    topped = {}
    for pay in pays:
        if pay.quantity_delta:
            topped[pay.order_id] = topped.get(pay.order_id, 0) + pay.quantity_delta
    running, out, seen = {}, {cid: {} for cid in targets}, set()
    for pay in pays:
        if pay.quantity_delta:
            units = pay.quantity_delta
        elif pay.order_id in seen:
            continue                      # a second non-top-up payment on one order
        else:
            seen.add(pay.order_id)
            units = pay.order.quantity - topped.get(pay.order_id, 0)
        cid = pay.order.campaign_id
        running[cid] = running.get(cid, 0) + units
        for m in (0.25, 0.5, 0.8, 1.0):
            if m not in out[cid] and running[cid] >= targets[cid] * m:
                out[cid][m] = pay.paid_at
    return out


def _ttm_pairs(p):
    cohort = list(_cohort(p))
    ms = _milestones(cohort)
    days = [(ms[c.id][1.0] - c.published_at).total_seconds() / 86400
            for c in cohort if c.id in ms and 1.0 in ms[c.id] and c.published_at]
    median = statistics.median(days) if days else None
    count = lambda m: sum(1 for c in cohort if m in ms.get(c.id, {}))  # noqa: E731
    last = "Reached MOQ" + (f" · median {median:.1f} days" if median is not None else "")
    return [("Published", len(cohort)), ("Reached 25%", count(0.25)),
            ("Reached 50%", count(0.5)), ("Reached 80%", count(0.8)), (last, count(1.0))]


def median_days_to_moq(p):
    cohort = list(_cohort(p))
    ms = _milestones(cohort)
    days = [(ms[c.id][1.0] - c.published_at).total_seconds() / 86400
            for c in cohort if 1.0 in ms.get(c.id, {}) and c.published_at]
    return statistics.median(days) if days else None


def _progress_rows(cohort):
    rows = [_campaign_row(c, c.committed_units, _progress(c)) for c in cohort]
    rows.sort(key=lambda r: (r["rate"], r["paid"]), reverse=True)
    return rows[:10]


def time_to_moq(p):
    cohort = list(_cohort(p))
    return len(cohort), _ttm_pairs, _progress_rows(cohort)


def _success_pairs(p):
    from apps.fulfillment.models import PurchaseOrder
    from apps.orders.models import Order
    cohort = _cohort(p)
    has_po = Exists(PurchaseOrder.objects.filter(campaign=OuterRef("pk")))
    reached = cohort.filter(Q(status="target_met") | Q(has_po)
                            | Q(moq_target__gt=0, committed_units__gte=F("moq_target")))
    delivered = cohort.filter(Exists(Order.objects.filter(campaign=OuterRef("pk"),
                                                          status="delivered")))
    return [("Published", cohort.count()), ("Reached MOQ", reached.count()),
            ("PO issued", cohort.filter(has_po).count()), ("Delivered", delivered.count())]


def campaign_success(p):
    cohort = list(_cohort(p))
    return len(cohort), _success_pairs, _progress_rows(cohort)


def _category_units(p):
    return list(_paid_orders(p).values("campaign__category__name")
                .annotate(units=Sum("quantity")).order_by("-units"))


def categories(p):
    from apps.campaigns.models import Campaign
    rows = _category_units(p)

    def pairs(_p):
        return [(r["campaign__category__name"] or "Uncategorised", r["units"] or 0)
                for r in rows[:12]]
    units = dict(_paid_orders(p).values("campaign").annotate(u=Sum("quantity"))
                 .values_list("campaign", "u"))
    camps = {c.id: c for c in Campaign.objects.filter(id__in=units).select_related("product")}
    top = sorted(units.items(), key=lambda kv: kv[1], reverse=True)[:10]
    by = [_campaign_row(camps[cid], u, _progress(camps[cid])) for cid, u in top if cid in camps]
    return len(units), pairs, by


def _refund_pairs(p):
    from apps.finance.models import Refund
    paid = _paid_orders(p)
    queued = paid.filter(Exists(Refund.objects.filter(order=OuterRef("pk"))))
    done = paid.filter(Exists(Refund.objects.filter(order=OuterRef("pk"), status="completed")))
    return [("Paid orders", paid.count()),
            ("Cancelled", paid.filter(status="cancelled").count()),
            ("Refund queued", queued.count()), ("Refunded", done.count())]


def refund_rate(p):
    from apps.campaigns.models import Campaign
    from apps.finance.models import Refund
    paid = _paid_orders(p)
    per = (paid.values("campaign").annotate(
        n=Count("id"),
        r=Count("id", filter=Q(Exists(Refund.objects.filter(order=OuterRef("pk"),
                                                            status="completed")))))
           .values_list("campaign", "n", "r"))
    camps = {c.id: c for c in Campaign.objects.filter(
        id__in=[x[0] for x in per]).select_related("product")}
    rows = [_campaign_row(camps[cid], r, (r / n) if n else 0) for cid, n, r in per
            if cid in camps]
    rows.sort(key=lambda r: (r["rate"], -r["paid"]))   # best (lowest refund rate) first
    return len(camps), _refund_pairs, rows[:10]


BUILDERS = {"conversion": conversion, "time-to-moq": time_to_moq,
            "campaign-success": campaign_success, "categories": categories,
            "refund-rate": refund_rate}


def report(slug, p):
    ncampaigns, pairs_fn, by_campaign = BUILDERS[slug](p)
    ranked = slug == "categories"
    pairs = pairs_fn(p)
    prev = p.shifted()
    prev_pairs = pairs_fn(prev) if (prev and not ranked) else None
    if prev_pairs and [lbl for lbl, _ in prev_pairs] != [lbl for lbl, _ in pairs]:
        # labels can differ only in the median suffix; align by position
        prev_pairs = [(pairs[i][0], c) for i, (_, c) in enumerate(prev_pairs)]
    steps = build_steps(pairs or [("No data", 0)], prev_pairs, with_drop=not ranked)
    out = {"slug": slug, "title": SLUGS[slug], "window": p.label, "campaigns": ncampaigns,
           "steps": steps, "by_campaign": by_campaign}
    bd = None if ranked else biggest_drop(steps)
    if bd:
        out["biggest_drop"] = bd
    _clean(steps)
    return out


def report_csv(slug, p):
    data = report(slug, p)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["row_type", "label", "campaign_id", "reference", "count", "share", "drop",
                "drop_delta", "paid", "rate"])
    for s in data["steps"]:
        delta = s.get("dropDelta")
        delta_num = (delta.replace(" pt", "").replace(MINUS, "-").lstrip("+")
                     if delta else "")
        w.writerow(["step", s["label"], "", "", s["count"], f"{s['share']:.4f}",
                    f"{s['drop']:.4f}" if "drop" in s else "", delta_num, "", ""])
    for r in data["by_campaign"]:
        w.writerow(["campaign", safe_cell(r["title"]), r["id"], r["reference"], "", "", "", "",
                    r["paid"], f"{r['rate']:.4f}"])
    return buf.getvalue(), f"{slug}-{p.window}.csv"


# --------------------------------------------------------------------------- overview
def _pct(v):
    return "-" if v is None else f"{v * 100:.1f}%"


def _rate(pairs, num_i, den_i=0):
    den = pairs[den_i][1]
    return (pairs[num_i][1] / den) if den else None


def _tile(slug, label, value, cur, prev, *, unit="pt", lower_is_better=False, note=""):
    t = {"slug": slug, "label": label, "value": value}
    if cur is not None and prev is not None:
        d = (cur - prev) * (100 if unit == "pt" else 1)
        good = (d < 0) if lower_is_better else (d > 0)
        t["delta"] = f"{'+' if d >= 0 else '-'}{abs(d):.1f}{'pt' if unit == 'pt' else 'd'}"
        t["deltaGood"] = good if abs(d) >= 0.05 else True
        t["note"] = note
    return t


def overview(p):
    prev = p.shifted()
    conv = _conversion_pairs(p)
    conv_prev = _conversion_pairs(prev) if prev else None
    succ, succ_prev = _success_pairs(p), (_success_pairs(prev) if prev else None)
    refs, refs_prev = _refund_pairs(p), (_refund_pairs(prev) if prev else None)
    med, med_prev = median_days_to_moq(p), (median_days_to_moq(prev) if prev else None)
    cats = _category_units(p)
    note = p.compare_note
    tiles = [
        _tile("conversion", "View → join conversion", _pct(_rate(conv, 4)),
              _rate(conv, 4), _rate(conv_prev, 4) if conv_prev else None, note=note),
        _tile("time-to-moq", "Median time to MOQ",
              "-" if med is None else f"{med:.1f} days", med, med_prev, unit="d",
              lower_is_better=True,
              note=("faster" if med is not None and med_prev is not None and med < med_prev
                    else "slower" if med is not None and med_prev is not None else note)),
        _tile("campaign-success", "Campaign success rate",
              "-" if _rate(succ, 1) is None else f"{_rate(succ, 1) * 100:.0f}%",
              _rate(succ, 1), _rate(succ_prev, 1) if succ_prev else None, note=note),
        {"slug": "categories", "label": "Top category",
         "value": (cats[0]["campaign__category__name"] or "Uncategorised") if cats else "-",
         **({"note": f"{cats[0]['units']:,} units"} if cats else {})},
        _tile("refund-rate", "Refund rate", _pct(_rate(refs, 3)), _rate(refs, 3),
              _rate(refs_prev, 3) if refs_prev else None, lower_is_better=True, note=note),
    ]

    # richer shape
    paid = _paid_orders(p)
    agg = paid.aggregate(gmv=Sum("total_amount"), units=Sum("quantity"), n=Count("id"))
    n = agg["n"] or 0
    aov = (agg["gmv"] / n) if n else None
    upo = (Decimal(agg["units"] or 0) / n) if n else None
    kpis = [{"label": t["label"], "value": t["value"],
             "sub": " ".join(x for x in (t.get("delta"), t.get("note")) if x) or None,
             "subTone": ("muted" if "delta" not in t else
                         "good" if t.get("deltaGood") else "bad"),
             "href": f"/ops/analytics/{t['slug']}"} for t in tiles]
    kpis.append({"label": "Avg order value",
                 "value": "-" if aov is None else f"₵ {aov:,.0f}",
                 "sub": None if upo is None else f"{upo:.1f} units / order",
                 "subTone": "muted"})
    has_views = conv[0][1] > 0
    fsteps = build_steps(conv if has_views else succ,
                         (conv_prev if has_views else succ_prev) if prev else None)
    bd = biggest_drop(fsteps)
    _clean(fsteps)
    fnote = (f"{bd['label']} {bd['note']}" if bd else None) if has_views else (
        "No storefront view events in this window yet, so this shows campaigns published "
        "→ MOQ → PO → delivered.")
    from apps.campaigns.models import Campaign
    failed = (Campaign.objects.filter(status="failed", closed_at__gte=p.start,
                                      closed_at__lt=p.end)
              .values("failure_reason").annotate(n=Count("id")).order_by("-n"))
    return {
        "window": p.label, "tiles": tiles, "kpis": kpis, "funnel": fsteps,
        "funnel_note": fnote,
        "top_categories": [{"name": r["campaign__category__name"] or "Uncategorised",
                            "units": r["units"] or 0} for r in cats[:5]],
        "failure_reasons": [{"label": FAILURE_LABELS.get(r["failure_reason"],
                                                         r["failure_reason"]),
                             "count": r["n"]} for r in failed],
        "average_order_value": None if aov is None else f"{aov:.2f}",
        "units_per_order": None if upo is None else f"{upo:.2f}",
    }
