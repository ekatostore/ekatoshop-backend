"""Platform services: settings (read/write), audit, analytics."""
from decimal import Decimal

from apps.ledger import chart
from apps.ledger import services as ledger

from .defaults import DEFAULTS
from .models import AuditLog, Setting


# --- Settings -------------------------------------------------------------
def get_settings(group):
    """DB payload layered over code defaults for a group."""
    base = dict(DEFAULTS.get(group, {}))
    row = Setting.objects.filter(group=group).first()
    if row:
        from .defaults import upgrade_payload
        base.update(upgrade_payload(group, row.payload or {}))
    return base


def get_setting(group, key, default=None):
    return get_settings(group).get(key, default)


def set_settings(group, payload, actor=None):
    row, _ = Setting.objects.update_or_create(
        group=group, defaults={"payload": payload, "last_edited_by": actor})
    record_audit("settings_changed", actor=actor, target_type="settings",
                 target_ref=group, metadata={"keys": sorted((payload or {}).keys()),
                                             "actor_name": getattr(actor, "full_name", None)})
    return row


# --- Audit ----------------------------------------------------------------
def record_audit(action, *, actor=None, target_type="", target_id=None,
                 target_ref="", metadata=None):
    """Append one audit row. `actor` must be a staff user or None (= System);
    anything else (a customer) is stored as None with the customer in metadata."""
    from apps.accounts.models import StaffUser

    from .audit import canonical_target_type
    meta = dict(metadata or {})
    if actor is not None and not isinstance(actor, StaffUser):
        meta.setdefault("by_customer", str(getattr(actor, "id", "")))
        actor = None
    return AuditLog.objects.create(
        action=action, actor=actor, actor_name=(actor.full_name if actor else "")[:120],
        target_type=canonical_target_type(target_type), target_id=target_id,
        target_ref=str(target_ref or "")[:64], metadata=_jsonable(meta))


def _jsonable(value):
    """Decimals, dates and UUIDs -> strings so metadata always serialises."""
    import datetime
    import uuid as _uuid
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (Decimal, _uuid.UUID)):
        return str(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return value


# --- Analytics ------------------------------------------------------------
def financial_summary():
    cash_paystack = ledger.balance(chart.CASH_PAYSTACK)
    cash_holding = ledger.balance(chart.CASH_HOLDING)
    escrow = ledger.balance(chart.CUSTOMER_ESCROW)
    refunds_payable = ledger.balance(chart.REFUNDS_PAYABLE)
    wallet = ledger.balance(chart.CUSTOMER_WALLET)
    liability = escrow + refunds_payable
    cash = cash_paystack + cash_holding
    cover = (cash / liability) if liability > 0 else None
    return {
        "cash_paystack": cash_paystack, "cash_holding": cash_holding,
        "escrow_held": escrow, "refund_liability": refunds_payable,
        "wallet_liability": wallet, "sales_revenue": ledger.balance(chart.SALES_REVENUE),
        "processing_fees": ledger.balance(chart.PROCESSING_FEES),
        "float_cover_ratio": (round(cover, 4) if cover is not None else None),
        "float_ok": (cover is None or cover >= Decimal("1.05")),
    }


def campaign_funnel():
    from django.db.models import Count

    from apps.campaigns.models import Campaign
    counts = dict(Campaign.objects.values_list("status").annotate(n=Count("id")))
    total_terminal = counts.get("target_met", 0) + counts.get("failed", 0)
    success_rate = (counts.get("target_met", 0) / total_terminal) if total_terminal else None
    return {"by_status": counts,
            "success_rate": (round(success_rate, 4) if success_rate is not None else None)}


def operations_summary():
    from django.db.models import Count

    from apps.finance.models import Refund
    from apps.fulfillment.models import Shipment
    from apps.orders.models import Order
    return {
        "orders_by_status": dict(Order.objects.values_list("status").annotate(n=Count("id"))),
        "open_refunds": Refund.objects.filter(
            status__in=["queued", "processing", "failed"]).count(),
        "shipments_in_transit": Shipment.objects.exclude(current_stage="delivered").count(),
    }


# --- Bulk import / export (Phase 10b) -------------------------------------
import csv  # noqa: E402

from django.utils import timezone  # noqa: E402
import io  # noqa: E402

from .models import ExportJob, ImportJob  # noqa: E402
from apps.common.spreadsheet import safe_row


def _resolve(model, value, name_field):
    import uuid as _uuid
    value = (value or "").strip()
    if not value:
        return None
    try:
        return model.objects.filter(id=_uuid.UUID(value)).first()
    except ValueError:
        return model.objects.filter(**{f"{name_field}__iexact": value}).first()


def _uncategorised():
    from apps.catalog.models import Category, DutyClass
    cat = Category.objects.filter(name="Uncategorised", parent__isnull=True).first()
    if cat:
        return cat
    dc = (DutyClass.objects.filter(name__iexact="General").first() or DutyClass.objects.first()
          or DutyClass.objects.create(name="Unclassified", duty_rate=Decimal("0")))
    return Category.objects.create(name="Uncategorised", duty_class=dc, is_visible=False,
                                   sort_order=9999)


def run_catalog_import(text, filename, actor, dry_run=False):
    """Upsert products by sku_code (update, never duplicate). Headers:
    sku_code,title,category,default_supplier,supplier_cost_cny,landed_cost_last,
    warranty_note (legacy landed_cost / warranty accepted). category and
    default_supplier take an id or a name; an empty category goes to
    "Uncategorised". dry_run=True returns the same result without writing."""
    from decimal import InvalidOperation

    from django.db import transaction

    from apps.catalog.models import Category, Product, Supplier

    class _Rollback(Exception):
        pass

    def money(v):
        v = (v or "").strip()
        return Decimal(v) if v else None

    result = {}
    try:
        with transaction.atomic():
            reader = csv.DictReader(io.StringIO(text))
            created = updated = 0
            errors = []
            for i, row in enumerate(reader, start=2):      # row 1 is the header
                row = {(k or "").strip(): v for k, v in row.items()}
                sku = (row.get("sku_code") or "").strip()
                if not sku:
                    errors.append({"row": i, "sku_code": "", "detail": "missing sku_code",
                                   "error": "missing sku_code"})
                    continue
                cat_raw = (row.get("category") or "").strip()
                cat = _resolve(Category, cat_raw, "name") if cat_raw else _uncategorised()
                if cat is None:
                    msg = f"unknown category '{cat_raw}'"
                    errors.append({"row": i, "sku_code": sku, "detail": msg, "error": msg})
                    continue
                defaults = {"title": (row.get("title") or "").strip() or sku, "category": cat}
                warranty = row.get("warranty_note", row.get("warranty"))
                if warranty is not None:
                    defaults["warranty_note"] = warranty.strip()
                sup_raw = (row.get("default_supplier") or "").strip()
                if sup_raw:
                    sup = _resolve(Supplier, sup_raw, "company_name")
                    if sup is None:
                        msg = f"unknown supplier '{sup_raw}'"
                        errors.append({"row": i, "sku_code": sku, "detail": msg, "error": msg})
                        continue
                    defaults["default_supplier"] = sup
                try:
                    for src, dst in (("supplier_cost_cny", "supplier_unit_cost_cny"),
                                     ("landed_cost_last", "landed_cost_last"),
                                     ("landed_cost", "landed_cost_last")):
                        v = money(row.get(src))
                        if v is not None:
                            defaults[dst] = v
                except InvalidOperation:
                    msg = "a cost isn't a number"
                    errors.append({"row": i, "sku_code": sku, "detail": msg, "error": msg})
                    continue
                with transaction.atomic():
                    _obj, was_created = Product.objects.update_or_create(sku_code=sku,
                                                                         defaults=defaults)
                created += int(was_created)
                updated += int(not was_created)
            result = {"type": "catalog", "filename": filename, "rows": created + updated
                      + len(errors), "created": created, "updated": updated, "errors": errors}
            if dry_run:
                raise _Rollback
    except _Rollback:
        return {**result, "dry_run": True, "status": "done"}
    job = ImportJob.objects.create(type="catalog", filename=filename, status="done",
                                   created_by=actor, rows=result["rows"],
                                   created=result["created"], updated=result["updated"],
                                   errors=result["errors"])
    record_audit("catalog_import", actor=actor, target_type="import", target_ref=filename,
                 metadata={"created": job.created, "updated": job.updated,
                           "errors": len(job.errors)})
    return job


def _csv(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow(safe_row(r))
    return buf.getvalue()


def export_orders_csv(actor, status=None, campaign=None, created_after=None, channel=None,
                      device=None):
    """status: comma-separated; campaign: UUID; created_after: YYYY-MM-DD."""
    from django.utils.dateparse import parse_date

    from apps.orders.models import Order
    qs = Order.objects.select_related("customer", "campaign").order_by("-created_at")
    filters = {}
    if status:
        parts = [p.strip() for p in status.split(",") if p.strip()]
        qs = qs.filter(status__in=parts)
        filters["status"] = parts
    if campaign:
        qs = qs.filter(campaign_id=campaign)
        filters["campaign"] = str(campaign)
    if channel:
        qs = qs.filter(source=channel)
        filters["channel"] = channel
    if device:
        qs = qs.filter(device=device)
        filters["device"] = device
    if created_after:
        day = parse_date(created_after)
        if day is None:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"created_after": "Use YYYY-MM-DD."})
        qs = qs.filter(created_at__date__gte=day)
        filters["created_after"] = day.isoformat()
    rows = [[o.code, o.customer.phone, o.campaign.code, o.quantity, str(o.total_amount),
             o.status, o.created_at.isoformat()] for o in qs]
    text = _csv(["order_code", "customer_phone", "campaign", "quantity", "total",
                 "status", "created_at"], rows)
    ExportJob.objects.create(type="orders", includes_pii=True, row_count=len(rows),
                             created_by=actor, filters=filters)
    record_audit("data_export", actor=actor, target_type="export", target_ref="orders",
                 metadata={"includes_pii": True, "rows": len(rows), "filters": filters})
    return text, len(rows)


def export_customers_csv(actor):
    from apps.accounts.models import Customer
    qs = Customer.objects.order_by("-created_at")
    rows = [[c.phone, c.full_name, c.email, str(c.wallet_balance), c.created_at.isoformat()]
            for c in qs]
    text = _csv(["phone", "full_name", "email", "wallet_balance", "created_at"], rows)
    ExportJob.objects.create(type="customers", includes_pii=True, row_count=len(rows),
                             created_by=actor)
    record_audit("data_export", actor=actor, target_type="export", target_ref="customers",
                 metadata={"includes_pii": True, "rows": len(rows)})
    return text, len(rows)


def export_campaigns_csv(actor, status=None, category=None):
    from apps.campaigns.models import Campaign
    qs = Campaign.objects.select_related("category").order_by("-created_at")
    if status:
        parts = [p.strip() for p in status.split(",") if p.strip()]
        qs = qs.filter(status__in=parts)
    if category:
        qs = qs.filter(category_id=category)
    rows = [[c.code, c.title, c.status, c.category.name, c.committed_units, c.moq_target,
             str(c.landed_cost_ghs or ""), c.deadline.isoformat(), c.created_at.isoformat()]
            for c in qs]
    text = _csv(["code", "title", "status", "category", "committed_units", "moq_target",
                 "landed_cost_ghs", "deadline", "created_at"], rows)
    ExportJob.objects.create(type="campaigns", includes_pii=False, row_count=len(rows),
                             created_by=actor)
    record_audit("data_export", actor=actor, target_type="export", target_ref="campaigns",
                 metadata={"rows": len(rows)})
    return text, len(rows)


# ============================ Finance dashboard ============================
def _period(month):
    """'YYYY-MM' -> (start, end) aware datetimes; end is capped at now."""
    import calendar
    from datetime import datetime, time

    from django.utils import timezone
    now = timezone.now()
    if month:
        try:
            y, m = (int(x) for x in month.split("-"))
            first = datetime(y, m, 1).date()
        except (ValueError, TypeError) as exc:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"month": "Use YYYY-MM."}) from exc
    else:
        today = timezone.localtime(now).date()
        first = today.replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    tz = timezone.get_current_timezone()
    start = datetime.combine(first, time.min, tzinfo=tz)
    end = min(datetime.combine(last, time.max, tzinfo=tz), now)
    return first, last, start, end


def _cover(bal):
    cash = bal.get(chart.CASH_PAYSTACK, 0) + bal.get(chart.CASH_HOLDING, 0)
    liab = bal.get(chart.CUSTOMER_ESCROW, 0) + bal.get(chart.REFUNDS_PAYABLE, 0)
    return (round(cash / liab, 4) if liab > 0 else None)


def _balances(as_of):
    return {r["code"]: r["balance"] for r in ledger.balance_rows(as_of=as_of)}


def cover_ratio(as_of=None):
    bal = _balances(as_of)
    c = _cover(bal)
    return {"as_of": as_of.isoformat() if as_of else None, "float_cover_ratio": c,
            "float_ok": c is None or c >= Decimal("1.05")}


def financial_dashboard(month=None):
    """Everything the finance dashboard shows for one month, in one call.
    Balances are as of the end of the month (or now for the current month);
    flows and P&L are for the month."""
    from datetime import datetime, time, timedelta

    from django.db.models import Count, Q, Sum
    from django.utils import timezone

    from apps.finance.models import Refund, Transfer
    from apps.fulfillment.models import PurchaseOrder
    from apps.ledger.models import JournalLine
    from apps.orders.models import Order, Payment
    first, last, start, end = _period(month)
    bal = _balances(end)
    money = lambda v: str((v or Decimal("0")).quantize(Decimal("0.01")))  # noqa: E731

    lines = JournalLine.objects.filter(posted_at__gte=start, posted_at__lte=end)
    flows = {r["account__code"]: (r["d"] or 0, r["c"] or 0) for r in
             lines.values("account__code").annotate(d=Sum("debit_amount"),
                                                    c=Sum("credit_amount"))}

    def income(code):
        d, c = flows.get(code, (0, 0))
        return Decimal(c) - Decimal(d)

    def expense(code):
        d, c = flows.get(code, (0, 0))
        return Decimal(d) - Decimal(c)

    revenue, delivery = income(chart.SALES_REVENUE), income(chart.DELIVERY_INCOME)
    cogs, freight, duty = expense(chart.COGS), expense(chart.FREIGHT_EXPENSE), \
        expense(chart.DUTY_EXPENSE)
    fees, referral = expense(chart.PROCESSING_FEES), expense(chart.REFERRAL_EXPENSE)
    gross = revenue - cogs
    net = revenue + delivery - cogs - freight - duty - fees - referral
    released = lines.filter(journal_entry__source_type="release",
                            account__code=chart.CUSTOMER_ESCROW).aggregate(
        v=Sum("debit_amount"))["v"]
    pays = Payment.objects.filter(status="succeeded", paid_at__gte=start, paid_at__lte=end) \
        .exclude(channel="wallet")
    refunds_paid = Transfer.objects.filter(purpose="refund", status="success",
                                           completed_at__gte=start, completed_at__lte=end)

    series, day = [], first
    last_day = min(last, timezone.localtime(end).date())
    tz = timezone.get_current_timezone()
    while day <= last_day:
        c = _cover(_balances(min(datetime.combine(day, time.max, tzinfo=tz), end)))
        series.append({"date": day.isoformat(), "float_cover_ratio": c})
        day += timedelta(days=1)

    cover = _cover(bal)
    pct = lambda a, b: (str((a / b * 100).quantize(Decimal("0.1"))) if b else None)  # noqa: E731
    return {
        "month": first.strftime("%Y-%m"), "as_of": end.isoformat(),
        "cash": {"paystack": money(bal.get(chart.CASH_PAYSTACK)),
                 "holding": money(bal.get(chart.CASH_HOLDING)),
                 "operating": money(bal.get(chart.CASH_OPERATING)),
                 "total": money(sum((bal.get(k, 0) for k in (
                     chart.CASH_PAYSTACK, chart.CASH_HOLDING, chart.CASH_OPERATING)),
                     Decimal("0")))},
        "liabilities": {"escrow": money(bal.get(chart.CUSTOMER_ESCROW)),
                        "refunds_payable": money(bal.get(chart.REFUNDS_PAYABLE)),
                        "wallet": money(bal.get(chart.CUSTOMER_WALLET)),
                        "vat_payable": money(bal.get(chart.VAT_PAYABLE)),
                        "accrued_freight_duty": money(bal.get(chart.ACCRUED_FREIGHT_DUTY))},
        "float_cover_ratio": cover, "float_ok": cover is None or cover >= Decimal("1.05"),
        "cover_series": series,
        "flows": {"collections": money(pays.aggregate(v=Sum("amount"))["v"]),
                  "collections_count": pays.count(),
                  "released": money(released),
                  "refunds_paid": money(refunds_paid.aggregate(v=Sum("amount"))["v"]),
                  "refunds_paid_count": refunds_paid.count(),
                  "supplier_payments": money(lines.filter(
                      journal_entry__source_type="supplier_payment",
                      account__code=chart.CASH_OPERATING).aggregate(
                      v=Sum("credit_amount"))["v"])},
        "pnl": {"revenue": money(revenue), "delivery_income": money(delivery),
                "cogs": money(cogs), "freight": money(freight), "duty": money(duty),
                "processing_fees": money(fees), "referral_expense": money(referral),
                "gross_margin": money(gross), "gross_margin_pct": pct(gross, revenue),
                "net_margin": money(net), "net_margin_pct": pct(net, revenue + delivery)},
        "counts": {
            "orders_placed": Order.objects.filter(created_at__gte=start,
                                                  created_at__lte=end).count(),
            "pos_issued": PurchaseOrder.objects.filter(issued_at__gte=start,
                                                       issued_at__lte=end).count(),
            "refunds_queued": Refund.objects.filter(created_at__gte=start,
                                                    created_at__lte=end).count(),
            "refunds_open": Refund.objects.filter(
                Q(status__in=["queued", "processing", "failed"])).count(),
            "refunds_by_status": dict(Refund.objects.values_list("status")
                                      .annotate(n=Count("id")))},
    }


# ============================ Orders export (csv / xlsx / pdf) ============
EXPORT_COLUMN_GROUPS = {
    "order": ["order_code", "created_at", "campaign", "product", "quantity", "unit_price",
              "delivery_fee", "total"],
    "status": ["status", "escrow_state", "on_hold", "shipment_stage", "refund_status"],
    "payment": ["payment_channel", "payment_provider", "payment_reference", "paid_at"],
    "customer_pii": ["customer_name", "customer_phone", "customer_email", "ship_to"],
}


def _order_rows(qs, columns):
    heads = [h for g in EXPORT_COLUMN_GROUPS if g in columns for h in EXPORT_COLUMN_GROUPS[g]]
    rows = []
    for o in qs:
        pay = next((p for p in o.payments.all() if p.status == "succeeded"), None)
        snap = o.ship_to_snapshot or {}
        v = {"order_code": o.code, "created_at": o.created_at.strftime("%Y-%m-%d %H:%M"),
             "campaign": o.campaign.code, "product": o.campaign.product.title,
             "quantity": o.quantity, "unit_price": str(o.unit_price_locked),
             "delivery_fee": str(o.delivery_fee), "total": str(o.total_amount),
             "status": o.status, "escrow_state": o.escrow_state,
             "on_hold": "yes" if o.is_held else "", "shipment_stage": o.shipment_stage or "",
             "refund_status": o.refund_status or "",
             "payment_channel": pay.channel if pay else "",
             "payment_provider": pay.provider if pay else "",
             "payment_reference": (pay.provider_reference or pay.paystack_reference) if pay else "",
             "paid_at": pay.paid_at.strftime("%Y-%m-%d %H:%M") if pay and pay.paid_at else "",
             "customer_name": o.customer.full_name, "customer_phone": o.customer.phone,
             "customer_email": o.customer.email,
             "ship_to": ", ".join(str(snap[k]) for k in ("line1", "area", "city") if snap.get(k))}
        rows.append([v[h] for h in heads])
    return heads, rows


def _render(fmt, heads, rows, title):
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = "Orders"
        ws.append(heads)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(safe_row(r))
        ws.freeze_panes = "A2"
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), ("application/vnd.openxmlformats-officedocument."
                                "spreadsheetml.sheet")
    if fmt == "pdf":
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=24, rightMargin=24,
                                topMargin=24, bottomMargin=24, title=title)
        t = Table([heads] + [[str(x) for x in r] for r in rows], repeatRows=1)
        t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 6.5),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25,
                                colors.HexColor("#d1d5db"))]))
        doc.build([Paragraph(title, getSampleStyleSheet()["Heading3"]), t])
        return buf.getvalue(), "application/pdf"
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(heads)
    w.writerows(safe_row(r) for r in rows)
    return out.getvalue(), "text/csv"


def export_orders(*, actor, params, fmt, columns, request=None):
    from apps.orders.views import AdminOrderFilter, AdminOrderViewSet
    base = AdminOrderViewSet().get_queryset()     # annotated: shipment stage, refund status
    qs = AdminOrderFilter(params, queryset=base, request=request).qs
    if params.get("channel"):
        qs = qs.filter(source=params["channel"])
    if params.get("device"):
        qs = qs.filter(device=params["device"])
    heads, rows = _order_rows(qs.select_related("customer", "campaign__product"), columns)
    pii = "customer_pii" in columns
    body, ctype = _render(fmt, heads, rows, f"Orders export · {timezone.localdate():%d %b %Y}")
    filters = {k: v for k, v in params.items() if k not in ("format", "columns", "page")}
    ExportJob.objects.create(type="orders", includes_pii=pii, row_count=len(rows),
                             created_by=actor, filters=filters, format=fmt, columns=columns,
                             status="done")
    record_audit("data_export", actor=actor, target_type="export", target_ref="orders",
                 metadata={"includes_pii": pii, "rows": len(rows), "filters": filters,
                           "format": fmt, "columns": columns,
                           "actor_name": getattr(actor, "full_name", None)})
    return body, ctype, f"orders-{timezone.localdate():%Y%m%d}.{fmt}"



def export_audit(*, actor, qs, params, fmt):
    import json
    heads = ["occurred_at", "actor_name", "action", "summary", "tone", "target_type",
             "target_ref", "metadata"]
    from .audit import describe
    rows = []
    for r in qs.order_by("-occurred_at")[:50000]:
        summary, tone = describe(r)
        rows.append([r.occurred_at.strftime("%Y-%m-%d %H:%M:%S"),
                     r.actor_name or ("System" if r.actor_id is None else ""), r.action,
                     summary, tone, r.target_type, r.target_ref,
                     json.dumps(r.metadata, ensure_ascii=False, sort_keys=True)])
    body, ctype = _render(fmt, heads, rows, "Audit log")
    filters = {k: v for k, v in params.items() if k not in ("format", "page")}
    ExportJob.objects.create(type="audit", includes_pii=False, row_count=len(rows),
                             created_by=actor, filters=filters, format=fmt, columns=heads,
                             status="done")
    record_audit("data_export", actor=actor, target_type="export_job", target_ref="audit",
                 metadata={"rows": len(rows), "filters": filters, "format": fmt})
    return body, ctype, f"audit-{timezone.localdate():%Y%m%d}.{fmt}"
