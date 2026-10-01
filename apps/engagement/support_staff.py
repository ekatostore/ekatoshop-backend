"""
The Ops support inbox: summary rows, filters, search, counts, read state and
assignment. Rows are built from subqueries so a page stays one query.
"""
from datetime import datetime, timezone as dt_tz

from django.db.models import (
    Count,
    DateTimeField,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce

from .enums import AuthorType
from .models import SupportMessage, SupportThread
from .support import delivery_url, staff_online

EPOCH = datetime(2000, 1, 1, tzinfo=dt_tz.utc)
STATUS_LABELS = {"open": "Open", "pending": "Waiting for customer", "resolved": "Resolved"}


def _msgs():
    return SupportMessage.objects.filter(thread=OuterRef("pk")).order_by("-created_at")


def annotated(qs=None):
    qs = qs if qs is not None else SupportThread.objects.all()
    last_staff = (SupportMessage.objects.filter(thread=OuterRef("pk"), author_type=AuthorType.STAFF,
                                                author_staff__isnull=False)
                  .order_by("-created_at").values("created_at")[:1])
    unread = (SupportMessage.objects.filter(thread=OuterRef("pk"), author_type=AuthorType.CUSTOMER,
                                            read_at__isnull=True)
              .order_by().values("thread").annotate(n=Count("id")).values("n"))
    qs = qs.select_related("customer", "order__campaign", "refund", "assigned_to").annotate(
        activity=Coalesce("last_activity_at", "created_at"),
        unread_by_staff=Coalesce(Subquery(unread, output_field=IntegerField()), 0),
        last_staff_at=Coalesce(Subquery(last_staff, output_field=DateTimeField()),
                               Value(EPOCH, output_field=DateTimeField())),
        last_body=Subquery(_msgs().values("body")[:1]),
        last_author=Subquery(_msgs().values("author_type")[:1]),
        last_kind=Subquery(_msgs().values("kind")[:1]),
        last_at=Subquery(_msgs().values("created_at")[:1]),
    )
    waiting = (SupportMessage.objects.filter(thread=OuterRef("pk"), author_type=AuthorType.CUSTOMER,
                                             created_at__gt=OuterRef("last_staff_at"))
               .order_by("created_at").values("created_at")[:1])
    return qs.annotate(waiting_since=Subquery(waiting, output_field=DateTimeField()))


def _phone_q(q):
    from apps.accounts.services import normalize_phone
    try:
        return Q(customer__phone=normalize_phone(q))
    except Exception:  # noqa: BLE001
        digits = "".join(ch for ch in q if ch.isdigit())
        return Q(customer__phone__contains=digits.lstrip("0")) if len(digits) >= 4 else Q(pk__in=[])


def inbox(params, user):
    from rest_framework.exceptions import ValidationError
    qs = annotated()
    st = params.get("status")
    if st == "active":
        qs = qs.filter(status__in=["open", "pending"])
    elif st in ("open", "pending", "resolved"):
        qs = qs.filter(status=st)
    elif st:
        raise ValidationError({"status": ["Use open, pending, resolved or active."]})
    if params.get("topic"):
        qs = qs.filter(topic=params["topic"])
    if params.get("has_refund") in ("true", "1"):
        qs = qs.filter(refund__isnull=False)
    elif params.get("has_refund") in ("false", "0"):
        qs = qs.filter(refund__isnull=True)
    if params.get("unread") in ("true", "1"):
        qs = qs.filter(unread_by_staff__gt=0)
    a = params.get("assigned")
    if a == "me":
        qs = qs.filter(assigned_to=user)
    elif a == "none":
        qs = qs.filter(assigned_to__isnull=True)
    elif a:
        qs = qs.filter(assigned_to_id=a)
    for k in ("customer", "order"):
        if params.get(k):
            qs = qs.filter(**{f"{k}_id": params[k]})
    q = (params.get("search") or params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(subject__icontains=q) | Q(customer__full_name__icontains=q)
                       | Q(customer__email__iexact=q) | Q(order__code__iexact=q)
                       | Q(refund__code__iexact=q) | _phone_q(q))
    o = params.get("ordering", "activity")
    if o == "waiting":                      # longest-waiting first
        from django.db.models import F
        return qs.order_by(F("waiting_since").asc(nulls_last=True), "-activity")
    if o == "created":
        return qs.order_by("-created_at")
    return qs.order_by("-activity")


def counts(user):
    base = annotated()
    return {"open": base.filter(status="open").count(),
            "pending": base.filter(status="pending").count(),
            "resolved": base.filter(status="resolved").count(),
            "active": base.filter(status__in=["open", "pending"]).count(),
            "unread": base.filter(unread_by_staff__gt=0).exclude(status="resolved").count(),
            "mine": base.filter(assigned_to=user).exclude(status="resolved").count(),
            "unassigned": base.filter(assigned_to__isnull=True)
            .exclude(status="resolved").count()}


# ------------------------------------------------------------------ payloads
def _staff(s):
    return {"id": str(s.id), "name": s.full_name, "avatar_url": s.avatar_url or None,
            "online": staff_online(s)} if s else None


def row(t):
    c, o, r = t.customer, t.order if t.order_id else None, t.refund if t.refund_id else None
    return {"id": str(t.id), "subject": t.subject, "status": t.status,
            "status_label": STATUS_LABELS.get(t.status, t.status), "topic": t.topic or None,
            "customer": {"id": str(c.id), "name": c.full_name, "phone": c.phone,
                         "avatar_url": c.avatar_url or None,
                         "email": c.email or None},
            "order": {"id": str(o.id), "code": o.code, "status": o.status,
                      "campaign_title": o.campaign.title} if o else None,
            "refund": {"id": str(r.id), "code": r.code, "status": r.status,
                       "amount": str(r.amount)} if r else None,
            "assigned_to": _staff(t.assigned_to),
            "last_message": {"preview": (getattr(t, "last_body", "") or "")[:140],
                             "author_type": getattr(t, "last_author", None),
                             "kind": getattr(t, "last_kind", None),
                             "at": getattr(t, "last_at", None)} if getattr(t, "last_at", None)
            else None,
            "unread_count": getattr(t, "unread_by_staff", 0),
            "waiting_since": getattr(t, "waiting_since", None) if t.status != "resolved" else None,
            "last_activity_at": getattr(t, "activity", None) or t.last_activity_at or t.created_at,
            "created_at": t.created_at}


def message(m):
    staff = m.author_type == AuthorType.STAFF
    out = {"id": str(m.id), "kind": m.kind, "author_type": m.author_type,
           "author": ({"id": str(m.author_staff_id), "name": m.author_staff.full_name}
                      if staff and m.author_staff_id else None),
           "author_name": (m.author_staff.full_name if staff and m.author_staff_id
                           else ("System" if staff else m.thread.customer.full_name)),
           "body": m.body, "attachments": [{**a, "url": delivery_url(a)}
                                           for a in (m.attachments or [])],
           "client_id": m.client_id or None, "created_at": m.created_at, "read_at": m.read_at}
    if m.kind == "action":
        out["action"] = m.action
    return out


def detail(thread_id):
    t = annotated().get(pk=thread_id)
    msgs = t.messages.select_related("author_staff", "thread__customer").order_by("created_at")
    return {**row(t), "messages": [message(m) for m in msgs]}


def mark_read(thread, user):
    from django.utils import timezone

    from apps.notifications.models import StaffAlert
    n = thread.messages.filter(author_type=AuthorType.CUSTOMER, read_at__isnull=True) \
        .update(read_at=timezone.now())
    StaffAlert.objects.filter(recipient=user, dedupe_key=f"support_message:{thread.id}",
                              read_at__isnull=True).update(read_at=timezone.now())
    return n
