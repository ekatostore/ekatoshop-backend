"""
Django email backend that sends through Resend, so every send_mail() /
EmailMessage / EmailMultiAlternatives in the codebase - attachments included -
goes through the API without changing any call site.

Optional per-message extras, set as attributes on the EmailMessage:
  message.resend_tags = {"type": "receipt"}      → Resend tags (dashboard filters)
  message.idempotency_key = "receipt-<order id>" → no duplicate on retries
"""
import logging
from email.mime.base import MIMEBase

from django.core.mail.backends.base import BaseEmailBackend

from . import resend

logger = logging.getLogger("ekatostore.email")

_SKIP_HEADERS = {"from", "to", "cc", "bcc", "reply-to", "subject", "content-type", "mime-version"}


def _attachments(message):
    out = []
    for a in message.attachments:
        if isinstance(a, MIMEBase):
            name = a.get_filename() or "attachment"
            data = a.get_payload(decode=True) or b""
            out.append((name, data, a.get_content_type()))
        else:
            name, content, mimetype = (tuple(a) + (None, None, None))[:3]
            data = content.encode("utf-8") if isinstance(content, str) else (content or b"")
            out.append((name or "attachment", data, mimetype))
    return out


class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages or []:
            if not message.recipients():
                continue
            html = None
            for content, mimetype in getattr(message, "alternatives", None) or []:
                if mimetype == "text/html":
                    html = content
            if getattr(message, "content_subtype", "plain") == "html":
                html, text = message.body, None
            else:
                text = message.body
            try:
                resend.send_email(
                    to=message.to, cc=message.cc, bcc=message.bcc, reply_to=message.reply_to,
                    from_email=message.from_email, subject=message.subject, text=text, html=html,
                    attachments=_attachments(message),
                    headers={k: v for k, v in (message.extra_headers or {}).items() if k.lower() not in _SKIP_HEADERS},
                    tags=getattr(message, "resend_tags", None),
                    idempotency_key=getattr(message, "idempotency_key", None),
                )
                sent += 1
            except resend.ResendError:
                logger.exception("Email to %s failed", message.to)
                if not self.fail_silently:
                    raise
        return sent
