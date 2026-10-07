"""
Checkout step-up (SIM swap / stolen session): on a NEW device - a browser this customer
hadn't used before, first seen in the last 7 days - an order to an address added in the
last 24 hours, or one spending GHS 500+ of wallet credit, needs a code sent to the
account's phone first. Once confirmed, that device is trusted for 24 hours.
"""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

WALLET_LIMIT = Decimal("500")
NEW_DEVICE_DAYS = 7
TRUST_HOURS = 24
PURPOSE = "stepup"


def is_new_device(session):
    from .models import CustomerSession
    if session is None or not getattr(session, "customer_id", None):
        return False
    others = CustomerSession.objects.filter(customer_id=session.customer_id).exclude(id=session.id)
    if not others.exists():
        return False                      # their first ever device: nothing to compare with
    if session.created_at < timezone.now() - timedelta(days=NEW_DEVICE_DAYS):
        return False
    return not others.filter(user_agent=session.user_agent, created_at__lt=session.created_at).exists()


def needs_step_up(customer, session, *, address=None, use_wallet=False):
    if session is None or (session.step_up_at and session.step_up_at > timezone.now() - timedelta(hours=TRUST_HOURS)):
        return False
    if not is_new_device(session):
        return False
    new_address = bool(address and address.created_at > timezone.now() - timedelta(hours=24))
    big_wallet = bool(use_wallet and Decimal(str(customer.wallet_balance or 0)) >= WALLET_LIMIT)
    return new_address or big_wallet
