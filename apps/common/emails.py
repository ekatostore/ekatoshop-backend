"""
What every Ekatostore email says. One function per email, plain values in,
an `Email` out - no database, no Django - so the words live in one place, are
easy to review, and render in `python manage.py preview_emails`.

Sending (footer, reply-to, attachments) is apps/accounts/notifications.send_branded().
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .email_render import BRAND, button, code, details, items, note, p


@dataclass
class Email:
    subject: str
    title: str
    preheader: str
    blocks: list
    audience: str = "customer"   # customer | staff | invitee | supplier
    reason: str = ""             # overrides the audience's default footer line


def cedis(v) -> str:
    try:
        return f"₵{Decimal(str(v)):,.2f}"
    except (InvalidOperation, ValueError):
        return str(v)


_METHODS = {
    "mtn": "MTN MoMo", "mtn_momo": "MTN MoMo", "momo": "Mobile money",
    "vod": "Telecel Cash", "telecel": "Telecel Cash", "vodafone": "Telecel Cash",
    "atl": "AirtelTigo Money", "tgo": "AirtelTigo Money", "airteltigo": "AirtelTigo Money",
    "card": "Card", "mobile_money": "Mobile money", "bank_transfer": "Bank transfer", "wallet": "Ekatostore wallet", "cash": "Cash",
}


def payment_method_label(value) -> str:
    """Paystack/channel codes → the names buyers know. A value that's already a
    display name ("MTN MoMo", "Visa" - it has capitals) is returned as it is."""
    if not value:
        return ""
    raw = str(value).strip()
    key = raw.lower()
    known = _METHODS.get(key) or _METHODS.get(key.split("_")[0])
    if known:
        return known
    return raw if raw != key else raw.replace("_", " ").capitalize()


def _first(name: str | None) -> str:
    return (name or "").strip().split(" ")[0] if name else ""


def _hi(name: str | None) -> str:
    first = _first(name)
    return f"Hi {first}," if first else "Hi there,"


# ---- Customers -----------------------------------------------------------------
def sign_in_code(value: str, *, reset: bool = False, minutes: int = 10) -> Email:
    if reset:
        return Email(
            subject=f"Your {BRAND} reset code: {value}",
            title="Reset your password",
            preheader=f"Your code is {value}. It expires in {minutes} minutes.",
            blocks=[
                p(f"Enter this code in {BRAND} to choose a new password."),
                code(value, f"Expires in {minutes} minutes"),
                note("Didn’t ask to reset your password? You can ignore this email - your password stays the same, "
                     "and nobody can change it without this code."),
            ],
            reason=f"You’re getting this because someone asked to reset the password on your {BRAND} account.",
        )
    return Email(
        subject=f"Your {BRAND} sign-in code: {value}",
        title="Your sign-in code",
        preheader=f"Your code is {value}. It expires in {minutes} minutes.",
        blocks=[
            p(f"Enter this code in {BRAND} to sign in."),
            code(value, f"Expires in {minutes} minutes"),
            note("Didn’t try to sign in? You can ignore this email - nobody can sign in without this code. "
                 "Never share it, not even with our team."),
        ],
        reason=f"You’re getting this because someone entered this email address to sign in to {BRAND}.",
    )


def confirm_email(name: str | None, link: str, *, hours: int = 48) -> Email:
    return Email(
        subject=f"Confirm your email for {BRAND}",
        title="Confirm your email",
        preheader="One tap to start getting receipts and order updates by email.",
        blocks=[
            p(_hi(name)),
            p("Confirm this address to get your receipts and order updates by email, and to sign in with an emailed code "
              "when your phone isn’t handy."),
            button("Confirm my email", link),
            p(f"This link works for {hours} hours.", small=True),
        ],
        reason=f"You’re getting this because this address was added to a {BRAND} account. "
               "If that wasn’t you, you can ignore this email.",
    )


def receipt(name: str | None, order_code: str, r: dict, order_url: str) -> Email:
    """`r` is apps.orders.buyer.receipt(order) - the same figures as the PDF."""
    line = (r.get("lines") or [{}])[0]
    meta = f"{line.get('qty', 1)} × {cedis(line.get('unit', 0))}"
    if line.get("tier"):
        meta += f" · {line['tier']} price"
    totals = [("Subtotal", cedis(line.get("total", 0)), False), ("Delivery", cedis(r.get("delivery", 0)), False)]
    vat = r.get("vat") or {}
    if vat.get("included") and Decimal(str(vat.get("amount") or 0)) > 0:
        totals.append((f"Includes VAT ({vat.get('rate')}%)", cedis(vat.get("amount")), False))
    if Decimal(str(r.get("wallet_applied") or 0)) > 0:
        totals.append(("Wallet credit used", "−" + cedis(r.get("wallet_applied")), False))
    totals.append(("Total paid", cedis(r.get("total", 0)), True))
    pay = r.get("payment") or {}
    paid_at = pay.get("paid_at") or r.get("issued_at")
    when = paid_at.strftime("%d %b %Y, %H:%M") if hasattr(paid_at, "strftime") else (str(paid_at) if paid_at else "")
    method = payment_method_label(pay.get("method"))
    return Email(
        subject=f"Your {BRAND} receipt for {order_code}",
        title="Thanks - here’s your receipt",
        preheader=f"{cedis(r.get('total', 0))} paid for order {order_code}. Your receipt is attached.",
        blocks=[
            p(f"{_hi(name)} your payment for order **{order_code}** is confirmed. The full receipt is attached as a PDF "
              "for your records."),
            items([(line.get("description") or "Your order", meta, cedis(line.get("total", 0)))], totals),
            details([("Receipt number", r.get("number")), ("Paid", when), ("Payment method", method),
                     ("Reference", pay.get("reference"))]),
            button("View your order", order_url),
            note(r.get("notes") or "Prices include import duty. Keep this receipt for returns and refunds."),
        ],
        reason=f"You’re getting this because you asked {BRAND} to email you this receipt.",
    )


# ---- Staff -------------------------------------------------------------------
def staff_invite(inviter: str | None, role: str | None, link: str, *, hours: int = 72) -> Email:
    who = inviter or "Your team"
    return Email(
        subject=f"You’re invited to {BRAND} Operations",
        title=f"Join the {BRAND} team",
        preheader=f"{who} invited you{' as ' + role if role else ''}. The invite expires in {hours} hours.",
        blocks=[
            p(f"**{who}** invited you to {BRAND} Operations{f' as **{role}**' if role else ''} - the console where "
              "the team runs campaigns, orders, shipments and payments."),
            button("Accept the invite", link),
            p(f"You’ll set your name and password. The invite expires in {hours} hours.", small=True),
            note("Not expecting this? You can ignore this email - no account is created until the invite is accepted."),
        ],
        audience="invitee",
        reason=f"You’re getting this because someone at {BRAND} invited this address.",
    )


def staff_reset(link: str, *, minutes: int = 30) -> Email:
    return Email(
        subject=f"Reset your {BRAND} password",
        title="Reset your password",
        preheader=f"Choose a new password. This link works once, for {minutes} minutes.",
        blocks=[
            p(f"We got a request to reset the password for your {BRAND} Operations account."),
            button("Choose a new password", link),
            p(f"This link works once, for {minutes} minutes. Resetting signs you out everywhere.", small=True),
            note("Didn’t ask for this? You can ignore this email - your password stays the same."),
        ],
        audience="staff",
    )


def staff_confirm_new_email(new_email: str, link: str, *, hours: int = 24) -> Email:
    return Email(
        subject=f"Confirm your new {BRAND} email",
        title="Confirm your new email",
        preheader=f"Make {new_email} your sign-in email. The link works for {hours} hours.",
        blocks=[
            p(f"Confirm **{new_email}** as the email you sign in to {BRAND} Operations with. Until you do, your old email "
              "keeps working."),
            button("Confirm new email", link),
            p(f"This link works for {hours} hours.", small=True),
        ],
        audience="staff",
        reason=f"You’re getting this because this address was entered as a new sign-in email on {BRAND}.",
    )


def staff_email_changed(new_email: str) -> Email:
    return Email(
        subject=f"Your {BRAND} sign-in email was changed",
        title="Your sign-in email changed",
        preheader=f"You now sign in with {new_email}.",
        blocks=[
            p(f"The sign-in email for your {BRAND} Operations account is now **{new_email}**. This address won’t get "
              "account emails any more."),
            note("Wasn’t you? Contact an Owner on your team straight away - they can lock the account and restore "
                 "access.", tone="warn"),
        ],
        audience="staff",
        reason=f"You’re getting this security email because this was the sign-in email for a {BRAND} account.",
    )


def staff_password_changed(when: str, account_url: str, *, others_signed_out: int = 0) -> Email:
    return Email(
        subject=f"Your {BRAND} password was changed",
        title="Your password was changed",
        preheader=f"Changed {when}. If this was you, there’s nothing to do.",
        blocks=[
            p(f"The password for your {BRAND} Operations account was changed on **{when}**."
              + (f" {others_signed_out} other session{'s were' if others_signed_out != 1 else ' was'} signed out."
                 if others_signed_out else "")),
            p("If this was you, there’s nothing to do."),
            note("Didn’t change it? Reset your password now and review your sessions, then tell an Owner on your team.",
                 tone="warn"),
            button("Review my account", account_url),
        ],
        audience="staff",
    )


def staff_new_sign_in(device: str, location: str, ip: str, when: str, account_url: str) -> Email:
    return Email(
        subject=f"New sign-in to your {BRAND} account",
        title="New sign-in to your account",
        preheader=f"{device} from {location}, {when}.",
        blocks=[
            p(f"Your {BRAND} Operations account was just signed in to from a new device or place."),
            details([("Device", device), ("Location", location), ("IP address", ip), ("Time", when)]),
            p("If this was you, there’s nothing to do."),
            note("Wasn’t you? Reset your password and sign out other sessions from My account → Sessions.", tone="warn"),
            button("Secure my account", account_url),
        ],
        audience="staff",
    )


# ---- Suppliers ------------------------------------------------------------------
def purchase_order(po_code: str, company: str, *, message: str = "", rows=()) -> Email:
    return Email(
        subject=f"Purchase order {po_code} from {company}",
        title=f"Purchase order {po_code}",
        preheader=f"Our purchase order {po_code} is attached as a PDF.",
        blocks=[
            *([p(m.strip()) for m in message.split("\n\n") if m.strip()] if message else
              [p(f"Please find our purchase order **{po_code}** attached as a PDF.")]),
            *([details(rows)] if rows else []),
            p("Please reply to this email to confirm the order, the price and the ready date, or with any questions."),
        ],
        audience="supplier",
        reason=f"Sent by {company} purchasing.",
    )


def generic(subject: str, message: str, audience: str = "customer") -> Email:
    return Email(subject=subject, title=subject, preheader=message.strip().split("\n")[0][:140],
                 blocks=[p(b.strip()) for b in message.split("\n\n") if b.strip()], audience=audience)
