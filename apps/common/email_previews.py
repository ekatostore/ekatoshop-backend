"""Sample data for every email - used by `manage.py preview_emails` (and tests)."""
from datetime import datetime

from . import emails
from .email_render import Footer, render

SITE = "https://ekatostore.com"

FOOTERS = {
    "customer": Footer(
        reason="You’re getting this because you have an Ekatostore account.",
        help_url=f"{SITE}/support", contact="WhatsApp 024 123 4567, help@ekatostore.co", address="Accra, Ghana",
    ),
    "staff": Footer(reason="Security email for Ekatostore staff. These can’t be turned off.",
                    help_url=f"{SITE}/ops/account", help_label="My account"),
    "invitee": Footer(reason="You’re getting this because someone at Ekatostore invited this address."),
    "supplier": Footer(reason="Sent by Ekatostore purchasing.", address="Accra, Ghana"),
}

RECEIPT = {
    "number": "RC-KG10472", "issued_at": datetime(2026, 9, 30, 14, 12),
    "lines": [{"description": "HP 250 G9 laptop", "campaign_code": "2041", "tier": "Tier 2", "qty": 1, "unit": "4250.00", "total": "4250.00"}],
    "delivery": "45.00", "vat": {"rate": "15", "amount": "560.22", "included": True}, "wallet_applied": "30.00", "total": "4265.00",
    "payment": {"method": "mtn_momo", "reference": "T2604KG10472", "paid_at": datetime(2026, 9, 30, 14, 12)},
    "notes": "Prices include import duty. Keep this receipt for returns and refunds.",
}


def samples():
    return {
        "customer-sign-in-code": emails.sign_in_code("482915"),
        "customer-reset-code": emails.sign_in_code("730461", reset=True),
        "customer-confirm-email": emails.confirm_email("Ama Mensah", f"{SITE}/verify-email?token=eyJjaWQiOi…"),
        "customer-receipt": emails.receipt("Ama Mensah", "KG-10472", RECEIPT, f"{SITE}/orders/7a1c"),
        "staff-invite": emails.staff_invite("Theo Agyei", "Support", f"{SITE}/ops/invite/Zq3…"),
        "staff-reset": emails.staff_reset(f"{SITE}/ops/reset?token=eyJzaWQiOi…"),
        "staff-confirm-new-email": emails.staff_confirm_new_email("theo@ekatostore.co", f"{SITE}/ops/confirm-email?token=eyJ…"),
        "staff-email-changed": emails.staff_email_changed("theo@ekatostore.co"),
        "staff-password-changed": emails.staff_password_changed("30 Sep 2026, 14:20", f"{SITE}/ops/account", others_signed_out=2),
        "staff-new-sign-in": emails.staff_new_sign_in("Chrome on Windows", "Kumasi, Ghana", "102.176.4.18", "30 Sep 2026, 11:52", f"{SITE}/ops/account"),
        "supplier-purchase-order": emails.purchase_order("PO-2041-01", "Ekatostore", rows=[("Product", "HP 250 G9 laptop"), ("Quantity", "100 units"), ("Total", "¥182,400.00"), ("Incoterm", "FOB Shenzhen"), ("Payment terms", "30% deposit"), ("Ship by", "15 Oct 2026")]),
        "notification": emails.generic("Your order has left Tema", "Good news - order KG-10472 cleared customs and is on its way to you.\n\nTrack it: https://ekatostore.com/orders/7a1c/tracking"),
    }


def render_all():
    """name → (subject, html, text)"""
    out = {}
    for name, e in samples().items():
        html, text = render(title=e.title, blocks=e.blocks, preheader=e.preheader,
                            footer=FOOTERS[e.audience] if not e.reason else Footer(**{**FOOTERS[e.audience].__dict__, "reason": e.reason}))
        out[name] = (e.subject, html, text)
    return out
