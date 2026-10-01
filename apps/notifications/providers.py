"""
Provider adapters. Email goes through Resend when RESEND_API_KEY is set
(apps/common/resend.py), SMS through Sailup when SAILUP_API_KEY is set
(apps/common/sailup.py); WhatsApp (Meta) and push (Firebase) are still logged
only. Each returns (ok, provider_message_id).
"""
import logging

from apps.common import resend
from apps.common.email_render import html_from_text
from apps.common.mailer import footer_for

logger = logging.getLogger("ekatostore.notifications")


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
        from apps.common import sailup
        if sailup.configured():
            from apps.accounts.notifications import report_sms_problem
            try:
                res = sailup.send_sms(to=to, body=body)
            except sailup.SailupError as exc:
                logger.warning("SMS to %s failed: %s", to, exc)
                report_sms_problem(exc)
                return False, ""
            if res.get("status") == "pending_balance":
                report_sms_problem(None, pending_balance=True)   # queued; goes out once topped up
            return True, res.get("id", "")
    logger.info("NOTIFY[%s] -> %s | %s", channel, to, body[:100])
    return True, f"stub-{channel}"
