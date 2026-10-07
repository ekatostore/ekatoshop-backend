"""
Staff alerts (the bell's `badge` channel). One row per recipient.

Recipients for a kind: active staff whose role can view the kind's area (and,
for moq_action, can move money) and whose preferences have badge on for it -
team defaults when they haven't saved any. email / push / SMS delivery (part 2)
will hang off `emit()` too.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

logger = logging.getLogger("ekatostore.alerts")

# kind -> (area, needs money role)
KINDS = {
    "target_reached": ("campaigns", False),
    "moq_action": ("purchase_orders", True),
    "closing_below_target": ("campaigns", False),
    "campaign_failed": ("campaigns", False),
    "po_overdue": ("purchase_orders", False),
    "shipment_exception": ("shipments", False),
    "refund_overdue": ("refunds_payouts", False),
    "payout_failed": ("refunds_payouts", False),
    "refund_review": ("refunds_payouts", False),
    "paystack_low_balance": ("ledger_finance", False),
    "float_cover": ("ledger_finance", False),
    "recon_unmatched": ("ledger_finance", False),
    "new_sign_in": ("", False),
    "staff_new_device": ("settings_admin", False),
    "approval_needed": ("refunds_payouts", True),
    "manual_unmatched": ("ledger_finance", False),
    "payout_flag": ("orders_customers", False),
    "customer_locked": ("orders_customers", False),
    "payment_mismatch": ("ledger_finance", True),
    "refund_spike": ("refunds_payouts", False),
    "staff_login_failures": ("settings_admin", False),
    "scam_report": ("messaging", False),
    "dispute_opened": ("ledger_finance", True),
    "risk_hold": ("orders_customers", False),
    "sms_ceiling": ("settings_admin", False),
    "sms_provider": ("settings_admin", False),
    "channel_not_connected": ("settings_admin", False),
    "product_demand": ("campaigns", False),
    "support_message": ("messaging", False),
    "mentioned": ("", False),
}


def _recipients(kind):
    from apps.accounts.models import StaffUser
    from apps.accounts.permissions import can_move_money, has_area_permission
    from apps.accounts.views_me import effective_prefs
    area, money = KINDS[kind]
    out = []
    for staff in StaffUser.objects.filter(is_active=True).select_related("role"):
        if area and not has_area_permission(staff, area, "view"):
            continue
        if money and not can_move_money(staff):
            continue
        prefs = effective_prefs(staff).get("alerts", {}).get(kind)
        badge = (prefs or {}).get("badge")
        if badge is None:            # kinds without a team default -> on
            badge = True
        if badge:
            out.append(staff)
    return out


def emit(kind, *, title, body="", tone="info", target_type="", target_id=None, target_ref="",
         dedupe_key=None, recipients=None):
    """Create (or refresh an unread duplicate of) the alert for each recipient."""
    from .models import StaffAlert
    area = KINDS.get(kind, ("", False))[0]
    people = recipients if recipients is not None else _recipients(kind)
    now = timezone.now()
    made = 0
    for staff in people:
        fields = {"kind": kind, "area": area, "tone": tone, "title": title[:120],
                  "body": body[:240], "target_type": target_type, "target_id": target_id,
                  "target_ref": str(target_ref or "")[:64]}
        if dedupe_key:
            existing = StaffAlert.objects.filter(recipient=staff, dedupe_key=dedupe_key,
                                                 read_at__isnull=True).first()
            if existing:
                for k, v in fields.items():
                    setattr(existing, k, v)
                existing.created_at = now
                existing.save()
                made += 1
                continue
        StaffAlert.objects.create(recipient=staff, dedupe_key=dedupe_key, created_at=now,
                                  **fields)
        made += 1
    return made


def sms_provider_problem(problem, *, title, body):
    """The SMS provider is refusing messages (no balance, bad key...). One alert per
    problem, refreshed rather than repeated while it stays unread."""
    return emit("sms_provider", title=title, body=body, tone="bad", dedupe_key=f"sms_provider:{problem}")


def safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - an alert must never break the action behind it
        logger.exception("staff alert %s failed", getattr(fn, "__name__", fn))
        return 0


def _cedis(v):
    return f"₵{Decimal(v or 0):,.0f}"


# ---------------------------------------------------------------- triggers
def campaign_target_met(c):
    from django.db.models import Sum

    from apps.orders.models import Order
    title = f"#{c.code} reached MOQ - {c.committed_units}/{c.moq_target}"
    emit("target_reached", title=title, body=c.title, tone="good", target_type="campaign",
         target_id=c.id, target_ref=c.code, dedupe_key=f"target_reached:{c.id}")
    held = (Order.objects.filter(campaign=c, escrow_state="held", status="awaiting_moq")
            .aggregate(s=Sum("total_amount"))["s"] or 0)
    emit("moq_action", title=title,
         body=f"Confirm to release {_cedis(held)} and issue the PO.", tone="good",
         target_type="campaign", target_id=c.id, target_ref=c.code,
         dedupe_key=f"moq_action:{c.id}")


def campaign_closing(c):
    progress = (c.committed_units / c.moq_target) if c.moq_target else 1
    if progress >= 0.8:
        return 0
    return emit("closing_below_target", title=f"#{c.code} closes in 24 hours at {progress:.0%}",
                body=f"{c.committed_units}/{c.moq_target} units - {c.title}", tone="info",
                target_type="campaign", target_id=c.id, target_ref=c.code,
                dedupe_key=f"closing_below_target:{c.id}")


def campaign_failed(c, *, awaiting_finance=False):
    body = ("Deadline passed below MOQ - buyers' money is held until Finance runs "
            "fail-and-refund." if awaiting_finance else "Refunds have been queued.")
    return emit("campaign_failed", title=f"#{c.code} missed MOQ - {c.committed_units}/{c.moq_target}",
                body=body, tone="bad", target_type="campaign", target_id=c.id,
                target_ref=c.code, dedupe_key=f"campaign_failed:{c.id}")


def shipment_exception(s):
    return emit("shipment_exception", title=f"{s.code} flagged",
                body=s.exception_note or "Shipment exception", tone="warn",
                target_type="shipment", target_id=s.id, target_ref=s.code,
                dedupe_key=f"shipment_exception:{s.id}")


def payout_failed(refund):
    again = " again" if (refund.attempts or 0) > 1 else ""
    return emit("payout_failed", title=f"Refund {refund.code} failed{again}",
                body=f"{_cedis(refund.amount)} · {refund.failure_reason or refund.failure_code}",
                tone="bad", target_type="refund", target_id=refund.id, target_ref=refund.code,
                dedupe_key=f"payout_failed:{refund.id}")


def refund_held(refund):
    return emit("refund_review", title=f"Refund {refund.code} needs approval",
                body=f"{_cedis(refund.amount)} · {refund.review_reason}", tone="warn",
                target_type="refund", target_id=refund.id, target_ref=refund.code,
                dedupe_key=f"refund_review:{refund.id}")


def paystack_low_balance(balance, floor):
    return emit("paystack_low_balance", title="Paystack balance is low",
                body=f"{_cedis(balance)} left (alert below {_cedis(floor)}) - instant refunds may fail. Top up.",
                tone="bad", target_type="", dedupe_key=None)


def refunds_overdue(refunds):
    for r in refunds:
        emit("refund_overdue", title=f"Refund {r.code} is almost overdue",
             body=f"{_cedis(r.amount)} due {timezone.localtime(r.sla_due_at):%d %b}",
             tone="warn", target_type="refund", target_id=r.id, target_ref=r.code,
             dedupe_key=f"refund_overdue:{r.id}")


def recon_unmatched(run, unmatched):
    return emit("recon_unmatched",
                title=f"{unmatched} unmatched line(s) in {run.provider} {run.statement_date}",
                body="Resolve them before accepting the reconciliation.", tone="warn",
                target_type="reconciliation", target_id=run.id,
                target_ref=f"{run.provider}:{run.statement_date}",
                dedupe_key=f"recon_unmatched:{run.id}")


def staff_new_device(staff, attempt):
    """To Owners/admins: someone ELSE signed in from a device or place not seen before."""
    from apps.accounts.security import device_label
    return emit("staff_new_device", title=f"{staff.full_name or staff.email} signed in from a new device",
                body=f"{device_label(attempt.user_agent)} · {attempt.location or attempt.ip or 'unknown location'}",
                tone="warn", target_type="staff_user", target_id=staff.id, target_ref=staff.email,
                dedupe_key=f"staff_new_device:{attempt.id}")


def approval_needed(approval):
    return emit("approval_needed", title=f"Second approval needed: {approval.get_kind_display()}",
                body=f"{_cedis(approval.amount)} · {approval.target_ref} · asked by "
                     f"{approval.requested_by.full_name or approval.requested_by.email}",
                tone="warn", target_type="approval", target_id=approval.id, target_ref=approval.target_ref,
                dedupe_key=f"approval_needed:{approval.id}")


def payout_flag(customer, why):
    return emit("payout_flag", title=f"Payout number changed: check {customer.full_name or customer.phone}",
                body=f"Flagged because the {why}. Payouts to it are on hold.", tone="warn",
                target_type="customer", target_id=customer.id, target_ref=customer.phone,
                dedupe_key=None)


def customer_locked(customer):
    return emit("customer_locked", title=f"{customer.full_name or customer.phone} locked their account",
                body="They used the 'Not you?' link: signed out everywhere, payouts and wallet frozen. "
                     "Contact them before unfreezing.", tone="bad",
                target_type="customer", target_id=customer.id, target_ref=customer.phone,
                dedupe_key=f"customer_locked:{customer.id}")


def payment_mismatch(order, detail):
    return emit("payment_mismatch", title=f"Payment amount mismatch on {order.code}",
                body=f"{detail}. The order is held - check before releasing.", tone="bad",
                target_type="order", target_id=order.id, target_ref=order.code,
                dedupe_key=f"payment_mismatch:{order.id}")


def refund_spike(count, hours):
    return emit("refund_spike", title=f"{count} refunds in the last {hours} hours",
                body="More cancellations than usual - check for a product, supplier or abuse problem.",
                tone="warn", target_type="", dedupe_key=None)


def staff_login_failures(count, minutes):
    return emit("staff_login_failures", title=f"{count} failed staff sign-ins in {minutes} minutes",
                body="Someone may be guessing staff passwords. Check Settings > Team > sign-in activity.",
                tone="bad", target_type="", dedupe_key=None)


def scam_report(thread):
    return emit("scam_report", title="Scam report from a customer",
                body=(thread.subject or "Someone may be impersonating Ekatostore")[:160], tone="bad",
                target_type="support_thread", target_id=thread.id, target_ref=thread.subject[:60],
                dedupe_key=f"scam_report:{thread.id}")


def dispute_opened(d):
    due = d.respond_by.strftime("%d %b") if d.respond_by else "soon"
    return emit("dispute_opened", title=f"Paystack dispute on {d.order.code if d.order_id else 'a payment'}",
                body=f"{_cedis(d.amount)} · respond by {due} - proof of delivery is on the Disputes page.",
                tone="bad", target_type="dispute", target_id=d.id, target_ref=d.paystack_id,
                dedupe_key=f"dispute:{d.paystack_id}:{d.status}")


def risk_hold(order, reasons):
    return emit("risk_hold", title=f"Order {order.code} held for a quick check",
                body=" + ".join(reasons) + ". Call the buyer, then release it.", tone="warn",
                target_type="order", target_id=order.id, target_ref=order.code,
                dedupe_key=f"risk_hold:{order.id}")


def manual_unmatched(count, total):
    return emit("manual_unmatched", title=f"{count} manual payment(s) not matched to a deposit",
                body=f"{_cedis(total)} recorded by staff with no matching bank/MoMo statement line yet - check them.",
                tone="warn", target_type="", dedupe_key=None)


def new_sign_in(staff, attempt):
    from apps.accounts.security import device_label
    return emit("new_sign_in", title="New sign-in to your account",
                body=f"{device_label(attempt.user_agent)} · {attempt.location or attempt.ip or 'unknown location'}",
                tone="info", target_type="staff_user", target_id=staff.id,
                target_ref=staff.email, recipients=[staff])


# ---------------------------------------------------------------- daily jobs
def po_overdue_job():
    from apps.fulfillment.models import PurchaseOrder
    today = timezone.localdate()
    n = 0
    for po in (PurchaseOrder.objects.filter(eta__lt=today)
               .exclude(stage__in=["shipped", "received"]).select_related("supplier")):
        days = (today - po.eta).days
        n += emit("po_overdue", title=f"{po.code} overdue by {days} day{'s' if days != 1 else ''}",
                  body=f"{po.supplier.company_name} · stage {po.stage.replace('_', ' ')}",
                  tone="warn", target_type="purchase_order", target_id=po.id,
                  target_ref=po.code, dedupe_key=f"po_overdue:{po.id}")
    return n


def float_cover_job():
    from apps.platform.services import cover_ratio, get_setting
    c = cover_ratio()["float_cover_ratio"]
    minimum = Decimal(str(get_setting("money", "min_float_cover", 1.05)))
    if c is None or Decimal(str(c)) >= minimum:
        return 0
    today = timezone.localdate()
    return emit("float_cover", title=f"Float cover {c:.2f}× - below {minimum}×",
                body="Cash on hand doesn't cover buyers' held money and refunds due.",
                tone="bad", target_type="ledger", target_ref=str(today),
                dedupe_key=f"float_cover:{today}")


def purge_job():
    from .models import StaffAlert
    now = timezone.now()
    read = StaffAlert.objects.filter(read_at__isnull=False,
                                     created_at__lt=now - timedelta(days=90)).delete()[0]
    unread = StaffAlert.objects.filter(read_at__isnull=True,
                                       created_at__lt=now - timedelta(days=180)).delete()[0]
    from .feed import purge as purge_feed
    return read + unread + purge_feed()



def support_message(thread, message):
    """A customer wrote: tell the assignee, or everyone on support if unassigned.
    One unread alert per thread, refreshed by each new message."""
    name = (thread.customer.full_name or "A customer").split()
    who = f"{name[0]} {name[-1][0]}." if len(name) > 1 else name[0]
    staff = thread.assigned_to
    recipients = [staff] if staff is not None and staff.is_active else None
    return emit("support_message", title=f"{who}: {thread.subject}"[:120],
                body=(message.body or "Sent an attachment")[:240], tone="info",
                target_type="support_thread", target_id=thread.id, target_ref=thread.subject[:64],
                dedupe_key=f"support_message:{thread.id}", recipients=recipients)
