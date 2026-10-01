"""
Global search for the ops console (⌘K). One query fans out over customers,
orders, transactions (payments + refunds), campaigns, products, suppliers,
purchase orders and shipments; each group is only searched if the caller's
role can view its area. Phone numbers match in any format ('024 551 7788',
'0245517788', '+233245517788') and pull in that customer's orders and
payments; MoMo / Paystack references match transactions.
"""
import time

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce

from apps.accounts.permissions import has_area_permission
from apps.common.text import local_phone, money_short, phone_fragment

GROUPS = ["customers", "orders", "transactions", "campaigns", "products", "suppliers",
          "purchase_orders", "shipments"]
LABELS = {"customers": "Customers", "orders": "Orders", "transactions": "Transactions",
          "campaigns": "Campaigns", "products": "Products", "suppliers": "Suppliers",
          "purchase_orders": "Purchase orders", "shipments": "Shipments"}
AREA = {"customers": "orders_customers", "orders": "orders_customers",
        "transactions": "orders_customers", "campaigns": "campaigns",
        "products": "campaigns", "suppliers": "campaigns",
        "purchase_orders": "purchase_orders", "shipments": "shipments"}

ORDER_STATUS = {"awaiting_moq": ("Awaiting MOQ", "warn"), "ordered": ("Ordered", "info"),
                "in_transit": ("In transit", "info"), "delivered": ("Delivered", "good"),
                "cancelled": ("Cancelled", "bad")}
CAMPAIGN_STATUS = {"draft": ("Draft", "neutral"), "live": ("Live", "info"),
                   "closing": ("Closing soon", "warn"), "target_met": ("Target met", "good"),
                   "failed": ("Failed", "bad"), "cancelled": ("Cancelled", "bad")}
PO_STAGE = {"issued": ("Issued", "neutral"), "deposit_sent": ("Deposit sent", "info"),
            "deposit_confirmed": ("Deposit confirmed", "info"),
            "in_production": ("In production", "info"), "shipped": ("Shipped", "info"),
            "received": ("Received", "good")}
SHIP_STAGE = {"dispatched": ("Supplier dispatch", "info"), "in_transit": ("In transit", "info"),
              "customs": ("Customs", "warn"), "warehouse": ("Warehouse", "info"),
              "out_for_delivery": ("Out for delivery", "info"),
              "delivered": ("Delivered", "good")}
PAYMENT_TONE = {"succeeded": "good", "pending": "neutral", "confirming": "neutral",
                "failed": "bad"}
REFUND_TONE = {"completed": "neutral", "queued": "warn", "processing": "warn",
               "failed": "bad"}

_MONEY = DecimalField(max_digits=16, decimal_places=2)


def _customers(q, frag, limit):
    from apps.accounts.models import Customer
    from apps.orders.models import Order
    cond = Q(full_name__icontains=q) | Q(email__icontains=q) | Q(referral_code__iexact=q)
    if frag:
        cond |= Q(phone__contains=frag)
    qs = Customer.objects.filter(cond)
    total = qs.count()
    held = (Order.objects.filter(customer=OuterRef("pk"), escrow_state="held")
            .values("customer").annotate(s=Sum("total_amount")).values("s"))
    rows = (qs.annotate(n_orders=Count("orders", distinct=True),
                        held=Coalesce(Subquery(held, output_field=_MONEY),
                                      Value(0, output_field=_MONEY)))
            .order_by("-created_at")[:limit])
    hits = []
    for c in rows:
        bits = [local_phone(c.phone), f"{c.n_orders} order{'s' if c.n_orders != 1 else ''}"]
        if c.held:
            bits.append(f"₵{money_short(c.held)} held")
        hits.append({"id": str(c.id), "title": c.full_name, "subtitle": " · ".join(bits),
                     "href": f"/ops/customers/{c.id}", "avatar_url": c.avatar_url or None})
    return total, hits


def _orders(q, frag, limit):
    from apps.orders.models import Order, Payment
    ref = Exists(Payment.objects.filter(order=OuterRef("pk")).filter(
        Q(provider_reference__iexact=q) | Q(paystack_reference__iexact=q)))
    cond = Q(code__icontains=q) | Q(customer__full_name__icontains=q) | Q(ref)
    if frag:
        cond |= Q(customer__phone__contains=frag)
    qs = Order.objects.filter(cond)
    total = qs.count()
    hits = []
    for o in (qs.select_related("campaign__product", "customer")
              .order_by("-created_at")[:limit]):
        label, tone = ORDER_STATUS.get(o.status, (o.status, "neutral"))
        if o.status != "cancelled" and o.escrow_state == "pending":
            label, tone = "Awaiting payment", "neutral"
        if o.is_held:
            label, tone = "On hold", "bad"
        hits.append({"id": str(o.id), "code": o.code,
                     "title": f"{o.campaign.product.title} #{o.campaign.code} · {o.quantity}u",
                     "subtitle": o.customer.full_name,
                     "status": label, "status_tone": tone, "href": f"/ops/orders/{o.id}"})
    return total, hits


def _transactions(q, frag, limit, include_refunds):
    from apps.finance.models import Refund
    from apps.orders.models import Payment
    cond = (Q(provider_reference__icontains=q) | Q(paystack_reference__icontains=q)
            | Q(order__code__iexact=q))
    if frag:
        cond |= Q(order__customer__phone__contains=frag)
    pays = Payment.objects.filter(cond).exclude(channel="wallet", amount=0)
    rows = [("payment", p) for p in pays.select_related("order").order_by("-created_at")[:limit]]
    total = pays.count()
    if include_refunds:
        rcond = Q(code__iexact=q) | Q(order__code__iexact=q)
        if frag:
            rcond |= Q(order__customer__phone__contains=frag)
        refunds = Refund.objects.filter(rcond)
        total += refunds.count()
        rows += [("refund", r) for r in
                 refunds.select_related("order").order_by("-created_at")[:limit]]
    rows.sort(key=lambda r: r[1].created_at, reverse=True)
    from apps.common.emails import payment_method_label
    hits = []
    for kind, obj in rows[:limit]:
        when = obj.created_at.strftime("%d %b").lstrip("0")
        order_code = obj.order.code if obj.order_id else ""
        if kind == "payment":
            received = obj.status == "succeeded"
            method = payment_method_label(obj.provider or getattr(obj, "channel", ""))
            hits.append({"id": str(obj.id),
                         "code": obj.provider_reference or obj.paystack_reference or "",
                         "title": f"Payment in · {when}",
                         "subtitle": " · ".join(x for x in (order_code, method) if x),
                         # Only money actually received gets a "+"; attempts say what happened.
                         "meta": f"{'+' if received else ''}₵{money_short(obj.amount)}",
                         "meta_tone": PAYMENT_TONE.get(obj.status, "neutral"),
                         "status": None if received else _status_label(obj.status),
                         "status_tone": PAYMENT_TONE.get(obj.status, "neutral"),
                         "href": f"/ops/orders/{obj.order_id}"})
        else:
            done = obj.status == "completed"
            hits.append({"id": str(obj.id), "code": obj.code,
                         "title": f"Refund out · {when}",
                         "subtitle": order_code,
                         "meta": f"−₵{money_short(obj.amount)}",
                         "meta_tone": REFUND_TONE.get(obj.status, "neutral"),
                         "status": None if done else _status_label(obj.status),
                         "status_tone": REFUND_TONE.get(obj.status, "neutral"),
                         "href": f"/ops/orders/{obj.order_id}"})
    return total, hits


def _status_label(status: str) -> str:
    """"abandoned" → "Abandoned" (sentence case, like every other pill)."""
    return (status or "").replace("_", " ").capitalize()


def _campaigns(q, frag, limit):
    from apps.campaigns.models import Campaign
    qs = Campaign.objects.filter(Q(code__iexact=q) | Q(title__icontains=q)
                                 | Q(product__title__icontains=q)
                                 | Q(product__sku_code__icontains=q))
    total = qs.count()
    hits = []
    for c in qs.order_by("-created_at")[:limit]:
        label, tone = CAMPAIGN_STATUS.get(c.status, (c.status, "neutral"))
        hits.append({"id": str(c.id), "code": c.code, "title": f"{c.title} #{c.code}",
                     "subtitle": f"{c.committed_units}/{c.moq_target} units · closes "
                                 f"{c.deadline.strftime('%d %b').lstrip('0')}",
                     "status": label, "status_tone": tone, "href": f"/ops/campaigns/{c.id}"})
    return total, hits


def _products(q, frag, limit):
    from apps.catalog.models import Product
    qs = Product.objects.filter(Q(sku_code__icontains=q) | Q(title__icontains=q))
    total = qs.count()
    hits = [{"id": str(p.id), "code": p.sku_code, "title": p.title,
             "subtitle": " · ".join(filter(None, [p.sku_code, p.category.name])),
             "status": None if p.is_active else "Inactive",
             "status_tone": None if p.is_active else "neutral",
             "href": f"/ops/products/{p.id}"}
            for p in qs.select_related("category").order_by("title")[:limit]]
    return total, hits


def _suppliers(q, frag, limit):
    from apps.catalog.models import Supplier
    cond = (Q(company_name__icontains=q) | Q(contact_person__icontains=q)
            | Q(email__icontains=q))
    if frag:
        cond |= Q(whatsapp_phone__contains=frag)
    qs = Supplier.objects.filter(cond)
    total = qs.count()
    hits = [{"id": str(s.id), "title": s.company_name,
             "subtitle": " · ".join(filter(None, [s.contact_person, s.city, s.country])),
             "href": f"/ops/suppliers/{s.id}"}
            for s in qs.order_by("company_name")[:limit]]
    return total, hits


def _purchase_orders(q, frag, limit):
    from apps.fulfillment.models import PurchaseOrder
    qs = PurchaseOrder.objects.filter(Q(code__icontains=q) | Q(campaign__code__iexact=q)
                                      | Q(supplier__company_name__icontains=q))
    total = qs.count()
    hits = []
    for po in qs.select_related("supplier", "campaign").order_by("-issued_at")[:limit]:
        label, tone = PO_STAGE.get(po.stage, (po.stage, "neutral"))
        hits.append({"id": str(po.id), "code": po.code,
                     "title": f"{po.code} · {po.supplier.company_name}",
                     "subtitle": (f"#{po.campaign.code} · {po.units}u" if po.campaign_id
                                  else f"{po.units}u"),
                     "status": label, "status_tone": tone,
                     "href": f"/ops/purchase-orders/{po.id}"})
    return total, hits


def _shipments(q, frag, limit):
    from apps.fulfillment.models import Shipment
    qs = Shipment.objects.filter(Q(code__icontains=q) | Q(route_origin__icontains=q)
                                 | Q(route_destination__icontains=q))
    total = qs.count()
    hits = []
    for s in qs.order_by("-created_at")[:limit]:
        label, tone = SHIP_STAGE.get(s.current_stage, (s.current_stage, "neutral"))
        if s.exception_flag:
            tone = "bad"
        hits.append({"id": str(s.id), "code": s.code,
                     "title": f"{s.code} · {s.route_origin} → {s.route_destination}".strip(" →·"),
                     "subtitle": f"{s.order_count} orders · {s.units}u",
                     "status": label, "status_tone": tone, "href": f"/ops/shipments/{s.id}"})
    return total, hits


def search(user, q, *, groups=None, limit=5):
    t0 = time.monotonic()
    q = (q or "").strip()
    out = []
    if len(q) >= 2:
        frag = phone_fragment(q)
        wanted = [g for g in GROUPS if not groups or g in groups]
        include_refunds = has_area_permission(user, "refunds_payouts", "view")
        for g in wanted:
            if not has_area_permission(user, AREA[g], "view"):
                continue
            if g == "transactions":
                total, hits = _transactions(q, frag, limit, include_refunds)
            else:
                total, hits = globals()[f"_{g}"](q, frag, limit)
            if total:
                out.append({"group": g, "label": LABELS[g], "total": total, "hits": hits})
    return {"took_ms": int((time.monotonic() - t0) * 1000), "groups": out}
