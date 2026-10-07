"""
Support chat (H1–H10) and the buyer view of failed refunds (H2).

Buyers never choose where a failed refund goes (decision): a failed refund opens
a support conversation and staff resolve it (retry / manual number / store credit).
"""
import re
from datetime import timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .enums import AuthorType, SupportStatus
from .models import SupportMessage, SupportThread

TOPICS = {"delivery": "Delivery", "refund": "Refund", "address": "Delivery address",
          "damaged": "Damaged item", "payment": "Payment", "other": "Question",
          "scam": "Scam report"}
MAX_BODY = 4000
MAX_ATTACHMENTS = 5
MAX_BYTES = 10 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "application/pdf"}
REPLIES_PER_MINUTE = 6


# ------------------------------------------------------------------ attachments
def clean_attachments(items, customer):
    """Only files from our own Cloudinary folder, images/PDF, ≤10 MB, ≤5."""
    items = items or []
    if not isinstance(items, list) or len(items) > MAX_ATTACHMENTS:
        raise ValidationError({"attachments": [f"Up to {MAX_ATTACHMENTS} files."]})
    cloud = getattr(settings, "CLOUDINARY_CLOUD_NAME", "")
    folder = f"{settings.CLOUDINARY_UPLOAD_FOLDER}/support/{customer.id}/"
    out = []
    for a in items:
        if not isinstance(a, dict):
            raise ValidationError({"attachments": ["Each file is {url, name, content_type, size}."]})
        url = str(a.get("url", ""))
        u = urlparse(url)
        if u.scheme != "https" or u.netloc != "res.cloudinary.com" or \
                not u.path.startswith(f"/{cloud}/") or folder not in u.path:
            raise ValidationError({"attachments": ["Upload files with shop/uploads/sign/ "
                                                   "(purpose: support) first."]})
        ctype = str(a.get("content_type", "")).lower()
        if ctype not in ALLOWED_TYPES:
            raise ValidationError({"attachments": ["Photos (JPEG, PNG, WebP, HEIC) or PDF only."]})
        size = int(a.get("size") or 0)
        if size <= 0 or size > MAX_BYTES:
            raise ValidationError({"attachments": ["Each file must be under 10 MB."]})
        out.append({"url": url, "name": str(a.get("name", ""))[:120], "content_type": ctype,
                    "size": size})
    return out


def delivery_url(a):
    """Images are served through a resized derivative, which drops EXIF (incl. GPS).
    f_auto converts formats browsers can't show (e.g. iPhone HEIC) to JPEG/WebP."""
    if a["content_type"].startswith("image/") and "/upload/" in a["url"]:
        return a["url"].replace("/upload/", "/upload/c_limit,w_2000,q_auto,f_auto/", 1)
    return a["url"]


# ------------------------------------------------------------------ payloads
def _first_name(staff):
    return (staff.full_name or "Support").split()[0] if staff else None


def message_payload(m):
    staff = m.author_type == AuthorType.STAFF
    out = {"id": str(m.id), "kind": m.kind, "author_type": m.author_type,
           "author_name": _first_name(m.author_staff) if staff else None, "body": m.body,
           "attachments": [{**a, "url": delivery_url(a)} for a in (m.attachments or [])],
           "client_id": m.client_id or None, "created_at": m.created_at,
           "read_at": m.read_at}
    if m.kind == "action":
        out["action"] = m.action
    return out


def staff_online(staff):
    from apps.accounts.models import StaffSession
    return StaffSession.objects.filter(
        staff=staff, revoked_at__isnull=True,
        last_active_at__gte=timezone.now() - timedelta(minutes=10)).exists()


def _agent(thread):
    """The buyer sees the assignee (else the last staff member who replied)."""
    staff = thread.assigned_to
    if staff is None:
        last = (thread.messages.filter(author_type=AuthorType.STAFF, author_staff__isnull=False)
                .select_related("author_staff").order_by("-created_at").first())
        staff = last.author_staff if last else None
    if staff is None:
        return None
    return {"first_name": _first_name(staff), "avatar_url": staff.avatar_url or None,
            "online": staff_online(staff)}


def _context(thread):
    o = thread.order
    return {"order_code": o.code, "campaign_title": o.campaign.title} if o else None


def thread_row(t):
    last = t.messages.order_by("-created_at").first()
    unread = t.messages.filter(author_type=AuthorType.STAFF, read_at__isnull=True).count()
    return {"id": str(t.id), "subject": t.subject, "status": t.status,
            "status_label": {"open": "Open", "pending": "Waiting for you",
                             "resolved": "Resolved"}.get(t.status, t.status),
            "topic": t.topic or None, "order": str(t.order_id) if t.order_id else None,
            "order_code": t.order.code if t.order_id else None,
            "campaign_title": t.order.campaign.title if t.order_id else None,
            "refund_id": str(t.refund_id) if t.refund_id else None,
            "last_message": {"preview": (last.body or "")[:140], "author_type": last.author_type,
                             "kind": last.kind, "at": last.created_at} if last else None,
            "unread_count": unread, "last_activity_at": t.last_activity_at or t.created_at,
            "created_at": t.created_at}


def thread_detail(t):
    return {**thread_row(t), "context": _context(t), "agent": _agent(t),
            "messages": [message_payload(m) for m in
                         t.messages.select_related("author_staff").order_by("created_at")]}


# ------------------------------------------------------------------ writing
def _touch(thread, status=None):
    thread.last_activity_at = timezone.now()
    fields = ["last_activity_at", "updated_at"]
    if status:
        thread.status = status
        fields.append("status")
    thread.save(update_fields=fields)


def add_message(thread, *, body, by_customer=None, by_staff=None, kind="text", action=None,
                attachments=None, client_id=""):
    """The only way messages are written. A customer message is always
    author_type=customer / author_staff=None, whatever the request said (H1)."""
    body = (body or "").strip()
    if len(body) > MAX_BODY:
        raise ValidationError({"body": [f"Keep messages under {MAX_BODY} characters."]})
    if kind == "text" and not body and not attachments:
        raise ValidationError({"body": ["Write a message or attach a file."]})
    if by_customer is not None:
        if client_id:
            dup = thread.messages.filter(client_id=client_id).first()
            if dup:
                return dup                        # retried optimistic send
        m = SupportMessage.objects.create(thread=thread, author_type=AuthorType.CUSTOMER,
                                          author_staff=None, body=body, kind="text",
                                          attachments=attachments or [],
                                          client_id=(client_id or "")[:64])
        _touch(thread, SupportStatus.OPEN)
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.support_message, thread, m)
        return m
    m = SupportMessage.objects.create(
        thread=thread, author_type=AuthorType.STAFF if by_staff else AuthorType.SYSTEM
        if hasattr(AuthorType, "SYSTEM") else AuthorType.STAFF,
        author_staff=by_staff, body=body, kind=kind, action=action or {},
        attachments=attachments or [], client_id=(client_id or "")[:64])
    _touch(thread, SupportStatus.PENDING if by_staff and kind != "event" else None)
    if by_staff and not thread.assigned_to_id:           # first responder owns it
        thread.assigned_to = by_staff
        thread.save(update_fields=["assigned_to", "updated_at"])
    if by_staff and kind != "event":
        _feed_reply(thread, m)
    return m


def post_event(thread, text):
    return add_message(thread, body=text, kind="event")


def _feed_reply(thread, m):
    from apps.notifications.models import FeedItem
    FeedItem.objects.get_or_create(
        dedupe_key=f"support:{m.id}",
        defaults={"customer": thread.customer, "kind": "support_reply", "category": "account",
                  "title": f"{_first_name(m.author_staff) or 'Support'} replied: {thread.subject}"[:160],
                  "body": (m.body or "")[:500], "link_type": "ticket", "link_id": thread.id})


def check_rate(thread, customer):
    recent = thread.messages.filter(author_type=AuthorType.CUSTOMER,
                                    created_at__gte=timezone.now() - timedelta(minutes=1)).count()
    if recent >= REPLIES_PER_MINUTE:
        from rest_framework.exceptions import Throttled
        raise Throttled(wait=60, detail="You're sending messages quickly - wait a moment.")


# ------------------------------------------------------------------ opening
def damage_window_hours():
    from apps.platform.services import get_setting
    return int(get_setting("refund", "damage_window_hours", 48))


@transaction.atomic
def open_thread(customer, *, topic, body, order=None, subject="", attachments=None,
                client_id=""):
    """-> (thread, existing: bool). One open thread per order + topic (H8)."""
    if topic not in TOPICS:
        raise ValidationError({"topic": [f"Use one of: {', '.join(TOPICS)}."]})
    files = clean_attachments(attachments, customer)
    if topic == "damaged":
        if order is None:
            raise ValidationError({"order": ["Choose the order that arrived damaged."]})
        if not files or not any(f["content_type"].startswith("image/") for f in files):
            raise ValidationError({"attachments": ["Add at least one photo of the damage."]})
        if not order.delivered_at:
            raise ValidationError({"order": ["This order hasn't been delivered yet."]})
        closes = order.delivered_at + timedelta(hours=damage_window_hours())
        if timezone.now() > closes:
            from apps.common.errors import ApiConflict
            raise ApiConflict("window_closed", "The damage-report window has closed.",
                              closed_at=closes.isoformat())
    existing = None
    if order is not None:
        existing = (SupportThread.objects.filter(customer=customer, order=order, topic=topic)
                    .exclude(status=SupportStatus.RESOLVED).first())
    if existing:
        if body or files:
            add_message(existing, body=body, by_customer=customer, attachments=files,
                        client_id=client_id)
        return existing, True
    subject = (subject or "").strip() or (f"{TOPICS[topic]} for {order.code}" if order
                                          else TOPICS[topic])
    t = SupportThread.objects.create(customer=customer, order=order, subject=subject[:160],
                                     topic=topic, last_activity_at=timezone.now())
    add_message(t, body=body, by_customer=customer, attachments=files, client_id=client_id)
    if topic == "scam":                    # possible impersonation - tell staff now
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.scam_report, t)
    return t, False


# ------------------------------------------------------------------ failed refunds (H2)
FAILURE_COPY = {
    "not_momo_registered": "The number we tried isn't registered for mobile money.",
    "name_mismatch": "The name on the MoMo account didn't match yours.",
    "account_closed": "That MoMo account is closed or blocked.",
    "limit_exceeded": "The wallet hit its daily limit, so the network sent it back.",
    "provider_unavailable": "The mobile-money network was down when we sent it.",
    "card_reversal_failed": "Your bank couldn't take the refund back onto the card.",
    "unknown": "The payout didn't go through.",
}
TEMPORARY = {"limit_exceeded", "provider_unavailable"}


def failure_code(refund):
    raw = (refund.failure_reason or "").lower()
    if refund.transfer_id and refund.transfer.destination == "original" and \
            refund.transfer.source_payment_id and refund.transfer.source_payment.card_last4:
        return "card_reversal_failed"
    if "name" in raw and ("match" in raw or "mismatch" in raw):
        return "name_mismatch"
    if "closed" in raw or "blocked" in raw or "inactive" in raw:
        return "account_closed"
    return {"invalid_account": "not_momo_registered", "limit_exceeded": "limit_exceeded",
            "provider_unavailable": "provider_unavailable",
            "insufficient_balance": "provider_unavailable",
            "reversed": "unknown"}.get(refund.failure_code or "", "unknown")


def retry_at(refund):
    from apps.platform.services import get_settings
    r = get_settings("refund")
    if refund.status != "failed" or failure_code(refund) not in TEMPORARY:
        return None
    if refund.attempts >= int(r.get("payout_retry_attempts", 2)) + 1:
        return None
    base = refund.last_attempt_at or refund.updated_at
    return base + timedelta(hours=int(r.get("payout_retry_hours", settings.REFUND_RETRY_HOURS)))


def refund_failure_payload(refund):
    """{failure, next_action, retry_at, ticket} for the buyer's refund."""
    if refund.status != "failed":
        return {"failure": None, "next_action": "none", "retry_at": None,
                "ticket": _ticket(refund)}
    from apps.finance.services import refund_destination
    code = failure_code(refund)
    dest = refund_destination(refund)
    method = ("card_reversal" if code == "card_reversal_failed" else
              "momo_reversal" if dest["method"] == "original" else "momo_transfer")
    when = retry_at(refund)
    return {"failure": {"code": code, "message": FAILURE_COPY[code],
                        "destination_masked": dest["masked"], "method": method,
                        "at": refund.last_attempt_at or refund.updated_at},
            "next_action": "wait" if when else "contact_support",
            "retry_at": when, "ticket": _ticket(refund)}


def _ticket(refund):
    t = refund.support_threads.order_by("-created_at").first()
    return {"id": str(t.id), "subject": t.subject} if t else None


def on_refund_failed(refund):
    """Open (or reuse) the buyer's conversation about this refund."""
    customer = refund.order.customer
    t = refund.support_threads.exclude(status=SupportStatus.RESOLVED).first()
    code = failure_code(refund)
    if t is None:
        t = SupportThread.objects.create(
            customer=customer, order=refund.order, refund=refund, topic="refund",
            subject=f"Refund {refund.code} couldn't be sent"[:160],
            last_activity_at=timezone.now())
    post_event(t, f"Refund {refund.code} of GHS {refund.amount:,.2f} didn't go through: "
                  f"{FAILURE_COPY[code]}")
    if code in TEMPORARY:
        post_event(t, "We'll try again automatically.")
    else:
        post_event(t, "Reply here and our team will sort out where to send it - or take it as "
                      "store credit now.")
    return t


def retry_failed_job():
    """Kept for callers of the old name - the rules live in
    apps.finance.services.retry_failed_refunds (one retry job, one rule set)."""
    from apps.finance import services as fin
    return fin.retry_failed_refunds(actor=None)
