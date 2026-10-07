"""
Protected payout number - the one place money can go outside a refund back to source.
Every change (self-service in Account, or the secure link Ops texts to the customer)
goes through set_payout_number():
  - self-service: only a saved MoMo wallet that passed the 1-cedi PIN check, confirmed
    with a code sent to the account's own phone ("payout" purpose - a login code can't do it);
  - a 48-hour hold before anything can be paid to a new number;
  - the wallet's registered name must match the account holder, else Ops reviews it;
  - an SMS to the OLD number (and the account phone) with a one-tap "Lock my account" link;
  - Ops is alerted on 3+ changes in 30 days, or a number already used on another account.
"Lock my account" signs out every device and freezes payouts and wallet spending.
"""
import re
from datetime import timedelta

from django.utils import timezone

HOLD_HOURS = 48
LOCK_SALT = "customer-lock"
LOCK_MAX_AGE = 14 * 86400


def _words(s):
    return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower())}


def name_matches(registered, full_name):
    """True / False, or None when the network gave no name to compare."""
    if not registered:
        return None
    return bool(_words(registered) & _words(full_name))


def usable_payout_number(customer):
    """The payout number, if money may be sent to it now (else None)."""
    if (not customer.momo_payout_number or customer.payouts_frozen or customer.payout_needs_review
            or (customer.payout_hold_until and customer.payout_hold_until > timezone.now())):
        return None
    return customer.momo_payout_number


def lock_url(customer):
    from apps.common.links import site_link

    from .services import make_signed_token
    return site_link(f"/lock?t={make_signed_token({'cid': str(customer.id)}, salt=LOCK_SALT)}")


def _sms(phone, text):
    from apps.engagement.services import _notif     # the sender the secure payout link uses
    _notif.send_sms(phone, text)


def set_payout_number(customer, number, *, via, actor=None, account_name=""):
    """The ONLY way to change a payout number after signup. Returns the customer."""
    from apps.orders.models import SavedMomo
    from apps.platform.services import record_audit
    old = customer.momo_payout_number
    if number == old:
        return customer
    now = timezone.now()
    match = name_matches(account_name, customer.full_name)
    customer.momo_payout_number = number
    customer.payout_set_at = now
    customer.payout_hold_until = now + timedelta(hours=HOLD_HOURS)
    customer.payout_needs_review = match is False
    customer.paystack_recipient_code = ""
    customer.save(update_fields=["momo_payout_number", "payout_set_at", "payout_hold_until",
                                 "payout_needs_review", "paystack_recipient_code", "updated_at"])
    record_audit("payout_number_updated", actor=actor, target_type="customer", target_id=customer.id,
                 target_ref=customer.phone, metadata={"via": via, "name_check": match,
                                                      "hold_hours": HOLD_HOURS})
    text = ("Your Ekatostore payout number was changed. Payouts to it start in 48 hours. "
            f"Not you? Lock your account now: {lock_url(customer)}")
    from apps.notifications import staff_alerts
    for phone in {p for p in (old, customer.phone) if p and p != number}:
        staff_alerts.safe(_sms, phone, text)
    recent = _changes_in_30_days(customer)
    shared = SavedMomo.objects.filter(phone=number).exclude(customer=customer).exists()
    if recent >= 3 or shared or match is False:
        why = ("name on the wallet doesn't match" if match is False
               else "used on another account" if shared else f"{recent} changes in 30 days")
        staff_alerts.safe(staff_alerts.payout_flag, customer, why)
    return customer


def _changes_in_30_days(customer):
    from apps.platform.models import AuditLog
    return AuditLog.objects.filter(action="payout_number_updated", target_id=customer.id,
                                   occurred_at__gte=timezone.now() - timedelta(days=30)).count()


def lock_account(token):
    """'Not you?' link: sign out everywhere, freeze payouts and wallet spending."""
    from .models import Customer, CustomerSession
    from .services import read_signed_token
    data = read_signed_token(token, LOCK_SALT, LOCK_MAX_AGE)
    if not data:
        return None
    customer = Customer.objects.filter(id=data.get("cid")).first()
    if not customer:
        return None
    CustomerSession.objects.filter(customer=customer, revoked_at__isnull=True).update(revoked_at=timezone.now())
    if not customer.payouts_frozen:
        customer.payouts_frozen = True
        customer.save(update_fields=["payouts_frozen", "updated_at"])
        from apps.platform.services import record_audit
        record_audit("customer_locked", actor=None, target_type="customer", target_id=customer.id,
                     target_ref=customer.phone, metadata={"via": "lock_link"})
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.customer_locked, customer)
    return customer


def alert_new_device(customer, session):
    """SMS on a sign-in from a device (browser) this customer hasn't used before."""
    from .models import CustomerSession
    others = CustomerSession.objects.filter(customer=customer).exclude(id=session.id)
    if not others.exists() or others.filter(user_agent=session.user_agent).exists():
        return False
    from .security import device_label
    where = session.location or "an unknown place"
    from apps.notifications import staff_alerts
    staff_alerts.safe(_sms, customer.phone,
                      f"New sign-in to your Ekatostore account: {device_label(session.user_agent)}, {where}. "
                      f"Not you? Lock your account: {lock_url(customer)}")
    return True
