"""
Sending branded emails (the words live in apps/common/emails.py, the layout in
email_render.py). send_branded() renders HTML + plain text, sets reply-to so a
reply reaches a person, attaches files, and tags the email for Resend.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from .email_render import BRAND, Footer, render
from .links import staff_link

logger = logging.getLogger("ekatostore.email")


def _national(e164: str) -> str:
    d = "".join(ch for ch in (e164 or "") if ch.isdigit())
    local = f"0{d[3:]}" if d.startswith("233") else d
    return f"{local[:3]} {local[3:6]} {local[6:]}".strip() if len(local) >= 9 else local


def _company() -> dict:
    try:
        from apps.platform.services import get_settings
        return get_settings("company") or {}
    except Exception:  # noqa: BLE001 - a footer must never stop an email
        logger.warning("Company settings unavailable for the email footer", exc_info=True)
        return {}


def footer_for(audience: str, reason: str = "", *, manage: bool = False) -> Footer:
    c = _company()
    site = getattr(settings, "PUBLIC_SHOP_URL", "").rstrip("/")
    address = c.get("address") or ""
    if audience == "staff":
        return Footer(reason=reason or f"Security email for {BRAND} staff. These can’t be turned off.",
                      help_url=staff_link("/account"), help_label="My account")
    if audience == "invitee":
        # Not a user yet: no "My account" link that couldn't work for them.
        return Footer(reason=reason or f"You’re getting this because someone at {BRAND} invited this address.")
    if audience == "supplier":
        return Footer(reason=reason or f"Sent by {BRAND} purchasing.", address=address)
    contact = ", ".join(x for x in (
        f"WhatsApp {_national(c['support_whatsapp'])}" if c.get("support_whatsapp") else "",
        c.get("support_email") or "",
    ) if x)
    # Every customer email also warns about impersonation (kept even when a reason is set).
    return Footer(reason=(reason or f"You’re getting this because you have an {BRAND} account.")
                  + " We never ask you to send money to a personal number. Every payment happens in the Ekatostore app.",
                  help_url=f"{site}/support" if site else "", contact=contact, address=address,
                  manage_url=f"{site}/account/notifications" if (manage and site) else "")


def send_branded(to, email, *, attachments=(), reply_to=None, tags=None, idempotency_key=None):
    """Send one apps.common.emails.Email. `attachments`: (filename, bytes, content_type)."""
    c = _company()
    html, text = render(title=email.title, blocks=email.blocks, preheader=email.preheader,
                        footer=footer_for(email.audience, email.reason))
    if reply_to is None:
        addr = c.get("email") if email.audience == "supplier" else c.get("support_email")
        reply_to = [addr] if addr else None
    msg = EmailMultiAlternatives(subject=email.subject, body=text,
                                 from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
                                 to=[to] if isinstance(to, str) else list(to), reply_to=reply_to)
    msg.attach_alternative(html, "text/html")
    for name, data, ctype in attachments:
        msg.attach(name, data, ctype)
    msg.resend_tags = {"audience": email.audience, **(tags or {})}
    msg.idempotency_key = idempotency_key
    msg.send(fail_silently=False)
    return msg
