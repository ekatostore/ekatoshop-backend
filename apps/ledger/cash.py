"""Cash movements for the transaction ledger: every posting to a cash
account on one day, with counterparty, reference, status and the running
balance after each movement."""
from datetime import datetime, time
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from . import chart
from .models import JournalLine

CASH_ACCOUNTS = (chart.CASH_PAYSTACK, chart.CASH_HOLDING, chart.CASH_OPERATING)


def _lookups(entries):
    """Batch-load the business records behind entries: id -> (counterparty, ref, status)."""
    from apps.finance.models import Refund, Transfer
    from apps.fulfillment.models import PurchaseOrder
    from apps.orders.models import Order, Payment
    ids = {}
    for e in entries:
        if e.source_id:
            ids.setdefault(e.source_type, set()).add(e.source_id)
    out = {}
    for p in Payment.objects.filter(id__in=ids.get("payment", ())).select_related(
            "order__customer"):
        out[p.id] = (p.order.customer.full_name,
                     p.provider_reference or p.paystack_reference or p.order.code, p.status)
    for r in Refund.objects.filter(id__in=ids.get("refund", set()) | ids.get("wallet", set())) \
            .select_related("order__customer", "transfer"):
        out[r.id] = (r.order.customer.full_name, r.code,
                     r.transfer.status if r.transfer_id else r.status)
    for o in Order.objects.filter(id__in=ids.get("release", ())).select_related("customer"):
        out[o.id] = ("Holding → Operating", o.code, "posted")
    for po in PurchaseOrder.objects.filter(
            id__in=ids.get("supplier_payment", set()) | ids.get("adjustment", set())) \
            .select_related("supplier"):
        out[po.id] = (po.supplier.company_name, po.code, "posted")
    for t in Transfer.objects.filter(id__in=ids.get("settlement", set()) | ids.get("refund", set())):
        out.setdefault(t.id, ("Stanbic holding" if t.purpose == "owner_sweep" else "Paystack",
                              t.reference, t.status))
    return out


def cash_movements(day, accounts=None):
    tz = timezone.get_current_timezone()
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day, time.max, tzinfo=tz)
    codes = [c for c in (accounts or CASH_ACCOUNTS) if c in CASH_ACCOUNTS]
    result = []
    for code in codes:
        before = JournalLine.objects.filter(account__code=code, posted_at__lt=start).aggregate(
            d=Sum("debit_amount"), c=Sum("credit_amount"))
        opening = (before["d"] or Decimal("0")) - (before["c"] or Decimal("0"))
        lines = list(JournalLine.objects.filter(account__code=code, posted_at__gte=start,
                                                posted_at__lte=end)
                     .select_related("journal_entry", "account")
                     .order_by("posted_at", "journal_entry__entry_no", "id"))
        info = _lookups([ln.journal_entry for ln in lines])
        running, rows = opening, []
        for ln in lines:
            amt = ln.debit_amount - ln.credit_amount
            running += amt
            e = ln.journal_entry
            cp, ref, status = info.get(e.source_id, (None, None, "posted"))
            rows.append({"id": ln.id, "posted_at": ln.posted_at.isoformat(),
                         "entry_no": e.entry_no, "direction": "in" if amt >= 0 else "out",
                         "amount": str(abs(amt)), "counterparty": cp, "reference": ref,
                         "status": status, "description": e.description,
                         "source_type": e.source_type,
                         "source_id": str(e.source_id) if e.source_id else None,
                         "balance_after": str(running)})
        result.append({"account": code, "name": lines[0].account.name if lines else
                       dict((c[0], c[1]) for c in chart.CHART)[code],
                       "opening_balance": str(opening), "closing_balance": str(running),
                       "movements": rows})
    return {"date": day.isoformat(), "accounts": result}
