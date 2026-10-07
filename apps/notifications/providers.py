"""
Provider adapters. Email goes through Resend when RESEND_API_KEY is set
(apps/common/resend.py), SMS through apps/common/sms.py (Ghana: Sailup, other
countries: Twilio). WhatsApp (Meta) and push (Firebase) have no provider
yet: a send on a channel without one raises NotConnected (logged only when
NOTIFICATIONS_ALLOW_STUBS is on - development and tests). Each returns
(ok, provider_message_id).
"""
import logging

from apps.common import resend
from apps.common.email_render import html_from_text
from apps.common.mailer import footer_for

logger = logging.getLogger("ekatostore.notifications")


CHANNEL_LABEL = {"email": "Email", "sms": "SMS", "whatsapp": "WhatsApp", "push": "Push"}


class NotConnected(Exception):
    """The channel has no provider set up, so nothing would actually be delivered."""


def is_connected(channel) -> bool:
    """Is a real provider configured for this channel right now? Email needs Resend,
    SMS needs Sailup; WhatsApp and push have no provider yet."""
    if channel == "email":
        return resend.configured()
    if channel == "sms":
        from apps.common import sms
        return sms.any_configured()
    return False


def stubs_allowed() -> bool:
    """Development and tests log unconnected sends instead of failing them; production never does."""
    from django.conf import settings
    return bool(getattr(settings, "NOTIFICATIONS_ALLOW_STUBS", False))


def not_connected_reason(channel) -> str:
    return f"not connected: {CHANNEL_LABEL.get(channel, channel)} has no provider set up"


def send(channel, *, to, subject, body, idempotency_key=None, tags=None):
    if channel == "email" and resend.configured():
        try:
            pid = resend.send_email(
                to=[to], subject=subject or "A message from Ekatostore", text=body,
                html=html_from_text(subject, body, footer=footer_for("customer", manage=True)),
                idempotency_key=idempotency_key,
                tags={"channel": "email", **(tags or {})},
            )
            return True, pid
        except resend.ResendError as exc:
            logger.warning("Email to %s failed: %s", to, exc)
            return False, ""
    if channel == "sms":
        from apps.common import sms   # Ghana -> Sailup, elsewhere -> Twilio
        if sms.configured_for(to):
            from apps.accounts.notifications import report_sms_problem
            try:
                res = sms.send(to, body)
            except sms.SmsError as exc:
                logger.warning("SMS to %s failed: %s", to, exc)
                report_sms_problem(exc)
                return False, ""
            if res.get("status") == "pending_balance":
                report_sms_problem(None, pending_balance=True)   # queued; goes out once topped up
            return True, res.get("id", "")
    # No provider for this channel. Never report a message as sent when nothing
    # went anywhere - except in development/tests, which only log it.
    if not stubs_allowed():
        raise NotConnected(not_connected_reason(channel))
    logger.info("NOTIFY[%s] -> %s | %s", channel, to, body[:100])
    return True, f"stub-{channel}"
