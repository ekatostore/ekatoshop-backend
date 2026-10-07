"""
POST /api/v1/notifications/webhooks/resend/ - delivery events from Resend.

Verifies the Svix signature on the raw body (RESEND_WEBHOOK_SECRET), ignores
repeats of the same event (svix-id), then updates the matching notification:
delivered → DELIVERED; bounced (permanent) → BOUNCED and the address is
suppressed; complained (marked as spam) → COMPLAINED and suppressed; failed /
suppressed → FAILED with the reason. Always answers 200 for a valid event so
Resend doesn't retry what we've already handled.
"""
import logging

from django.conf import settings
from django.core.cache import cache
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common import resend

from .enums import NotificationStatus
from .models import EmailSuppression, Notification

logger = logging.getLogger("ekatostore.email")

STATUS = {
    "email.delivered": NotificationStatus.DELIVERED,
    "email.bounced": NotificationStatus.BOUNCED,
    "email.complained": NotificationStatus.COMPLAINED,
    "email.failed": NotificationStatus.FAILED,
    "email.suppressed": NotificationStatus.FAILED,
}
SUPPRESS = {"email.bounced": "bounced", "email.complained": "complained", "email.suppressed": "suppressed"}


def _reason(event_type, data):
    if event_type == "email.bounced":
        b = data.get("bounce") or {}
        return f"bounced: {b.get('message') or b.get('type') or 'permanent'}"[:255]
    if event_type == "email.complained":
        return "recipient marked it as spam"
    if event_type == "email.failed":
        return f"failed: {(data.get('failed') or {}).get('reason') or 'unknown'}"[:255]
    if event_type == "email.suppressed":
        return "suppressed by Resend (earlier bounce or complaint)"
    return ""


@extend_schema(exclude=True)   # called by the provider, not part of the public API
class ResendWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        secret = getattr(settings, "RESEND_WEBHOOK_SECRET", "")
        if not secret:
            return Response({"detail": "Resend webhook secret not configured."}, status=503)
        raw = request.body
        try:
            event = resend.verify_webhook(raw, request.headers, secret)
        except resend.WebhookError as exc:
            logger.warning("Rejected Resend webhook: %s", exc)
            return Response({"detail": "invalid signature"}, status=400)

        msg_id = request.headers.get("svix-id") or request.headers.get("webhook-id")
        if msg_id and not cache.add(f"resend-webhook:{msg_id}", 1, timeout=60 * 60 * 24):
            return Response({"ok": True, "duplicate": True})

        kind = event.get("type", "")
        data = event.get("data") or {}
        email_id = data.get("email_id") or ""
        status = STATUS.get(kind)
        if status and email_id:
            n = Notification.objects.filter(provider_message_id=email_id).first()
            if n and not (status == NotificationStatus.DELIVERED and n.status in (NotificationStatus.BOUNCED, NotificationStatus.COMPLAINED)):
                n.status = status
                n.error = _reason(kind, data)
                n.save(update_fields=["status", "error", "updated_at"])
        if kind in SUPPRESS:
            for addr in data.get("to") or []:
                EmailSuppression.objects.get_or_create(email=addr.strip().lower(),
                                                       defaults={"reason": SUPPRESS[kind], "detail": _reason(kind, data)})
            logger.info("Suppressed %s after %s", data.get("to"), kind)
        return Response({"ok": True})


SAILUP_FAILED = {"failed", "expired", "rejected"}


@extend_schema(exclude=True)   # called by the provider, not part of the public API
class SailupWebhookView(APIView):
    """
    POST /api/v1/notifications/webhooks/sailup/ - SMS delivery outcomes from Sailup.

    Verifies X-Sailup-Signature on the raw body (SAILUP_WEBHOOK_SECRET), ignores
    repeats of the same delivery (X-Sailup-Delivery-Id), then updates the matching
    notification: delivered -> DELIVERED; failed / expired / rejected -> FAILED
    with the reason. Sign-in codes are sent directly (not as notifications), so
    their events find no row and are simply acknowledged.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        from apps.common import sailup
        secret = getattr(settings, "SAILUP_WEBHOOK_SECRET", "")
        if not secret:
            return Response({"detail": "Sailup webhook secret not configured."}, status=503)
        try:
            event = sailup.verify_webhook(request.body, request.headers, secret)
        except sailup.WebhookError as exc:
            logger.warning("Rejected Sailup webhook: %s", exc)
            return Response({"detail": "invalid signature"}, status=400)

        delivery = request.headers.get("X-Sailup-Delivery-Id")
        if delivery and not cache.add(f"sailup-webhook:{delivery}", 1, timeout=60 * 60 * 24):
            return Response({"ok": True, "duplicate": True})

        data = event.get("data") or {}
        outcome = (data.get("delivery_status") or str(event.get("event", "")).removeprefix("message.")).lower()
        message_id = data.get("message_id") or ""
        n = Notification.objects.filter(provider_message_id=message_id).first() if message_id else None
        if n is not None and (outcome == "delivered" or outcome in SAILUP_FAILED):
            n.status = NotificationStatus.DELIVERED if outcome == "delivered" else NotificationStatus.FAILED
            n.error = "" if outcome == "delivered" else f"SMS {outcome}"
            n.save(update_fields=["status", "error", "updated_at"])
        elif outcome in SAILUP_FAILED:
            logger.info("SMS %s for %s (not a notification, e.g. a sign-in code)", outcome, data.get("recipient"))
        return Response({"ok": True})


TWILIO_FAILED = {"failed", "undelivered"}


class TwilioWebhookView(APIView):
    """
    POST /api/v1/notifications/webhooks/twilio/ - SMS delivery outcomes from Twilio (numbers
    outside Ghana). Verifies X-Twilio-Signature (TWILIO_AUTH_TOKEN), ignores repeats, then
    updates the matching notification like the Sailup webhook does.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        from apps.common import twilio
        token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
        if not token:
            return Response({"detail": "Twilio not configured."}, status=503)
        params = {k: request.POST.get(k) for k in request.POST}
        url = getattr(settings, "TWILIO_STATUS_CALLBACK_URL", "") or request.build_absolute_uri()
        if not twilio.valid_signature(url, params, request.headers.get("X-Twilio-Signature", ""), token):
            logger.warning("Rejected Twilio webhook (bad signature)")
            return Response({"detail": "invalid signature"}, status=400)
        sid, outcome = params.get("MessageSid", ""), (params.get("MessageStatus") or "").lower()
        if not cache.add(f"twilio-webhook:{sid}:{outcome}", 1, timeout=60 * 60 * 24):
            return Response({"ok": True, "duplicate": True})
        n = Notification.objects.filter(provider_message_id=sid).first() if sid else None
        if n is not None and (outcome == "delivered" or outcome in TWILIO_FAILED):
            n.status = NotificationStatus.DELIVERED if outcome == "delivered" else NotificationStatus.FAILED
            n.error = "" if outcome == "delivered" else f"SMS {outcome} (Twilio {params.get('ErrorCode') or ''})".strip()
            n.save(update_fields=["status", "error", "updated_at"])
        elif outcome in TWILIO_FAILED:
            logger.info("SMS %s for %s (not a notification, e.g. a sign-in code)", outcome, params.get("To"))
        return Response({"ok": True})

