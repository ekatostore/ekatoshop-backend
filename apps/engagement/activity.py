"""One merged, newest-first activity feed for a customer (CRM Activity tab)."""


def customer_activity(customer, limit=100):
    from apps.finance.models import Refund
    from apps.notifications.models import Notification
    from apps.orders.models import Order, OrderEvent, Payment
    from apps.platform.models import AuditLog

    from .models import CustomerNote, SupportMessage
    items = []

    def add(at, kind, title, **extra):
        if at:
            items.append({"at": at.isoformat(), "kind": kind, "title": title, **extra})

    for o in Order.objects.filter(customer=customer).select_related("campaign") \
            .order_by("-created_at")[:limit]:
        add(o.created_at, "order", f"Order {o.code} · {o.campaign.title} ×{o.quantity}",
            order_id=str(o.id), status=o.status)
    for ev in OrderEvent.objects.filter(order__customer=customer).exclude(type="created") \
            .select_related("order", "actor").order_by("-created_at")[:limit]:
        add(ev.created_at, "order_event", f"{ev.order.code}: {ev.description or ev.type}",
            order_id=str(ev.order_id), type=ev.type,
            actor_name=ev.actor.full_name if ev.actor_id else None)
    for p in Payment.objects.filter(order__customer=customer, status="succeeded") \
            .exclude(channel="wallet", amount=0).select_related("order") \
            .order_by("-paid_at")[:limit]:
        add(p.paid_at, "payment", f"Paid {p.amount:,.2f} · {p.provider or p.channel}",
            order_id=str(p.order_id), reference=p.provider_reference or p.paystack_reference)
    for r in Refund.objects.filter(order__customer=customer).order_by("-created_at")[:limit]:
        add(r.created_at, "refund", f"Refund {r.code} · {r.amount:,.2f} ({r.status})",
            order_id=str(r.order_id), refund_id=str(r.id))
        if r.completed_at:
            add(r.completed_at, "refund", f"Refund {r.code} completed",
                refund_id=str(r.id))
    for m in SupportMessage.objects.filter(thread__customer=customer) \
            .select_related("thread").order_by("-created_at")[:limit]:
        add(m.created_at, "support", f"{'Buyer' if m.author_type == 'customer' else 'Staff'} "
            f"on “{m.thread.subject}”: {m.body[:120]}", thread_id=str(m.thread_id))
    for n in CustomerNote.objects.filter(customer=customer).select_related("author") \
            .order_by("-created_at")[:limit]:
        add(n.created_at, "note", n.body[:160],
            actor_name=n.author.full_name if n.author_id else None)
    for n in Notification.objects.filter(recipient=customer).select_related("template") \
            .order_by("-created_at")[:limit]:
        add(n.created_at, "message",
            f"{n.channel.upper() if n.channel == 'sms' else n.channel.title()} {n.status}"
            + (f" · {n.template.key}" if n.template_id else ""))
    for a in AuditLog.objects.filter(target_type="customer", target_id=customer.id) \
            .order_by("-occurred_at")[:limit]:
        add(a.occurred_at, "account", a.action.replace("_", " "))
    items.sort(key=lambda x: x["at"], reverse=True)
    return items[:limit]
