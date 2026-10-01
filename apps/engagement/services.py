"""
Engagement services - referrals (wallet earn).

record_referral() links a new signup to a referrer (pending). grant_referral_
on_first_order() credits the referrer's wallet once the referred buyer makes
their first paid order, posting Dr Referral Expense / Cr Customer Wallet. It is
idempotent (status guard) and called best-effort from the payment flow so a
referral hiccup can never roll back a customer's payment.
"""
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Customer
from apps.common.money import to_money
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource

from .enums import ReferralStatus
from .models import Referral

logger = logging.getLogger("ekatostore.engagement")


def record_referral(referrer_code, referred_customer):
    """Create a pending referral from a signup's referral_code. Best-effort."""
    if not referrer_code:
        return None
    referrer = Customer.objects.filter(referral_code=referrer_code).first()
    if not referrer or referrer.id == referred_customer.id:
        return None
    if Referral.objects.filter(referred=referred_customer).exists():
        return None
    return Referral.objects.create(referrer=referrer, referred=referred_customer,
                                   credit_amount=settings.REFERRAL_CREDIT_AMOUNT)


@transaction.atomic
def grant_referral_on_first_order(customer, actor=None):
    """Credit the referrer's wallet for a successful referral. Idempotent."""
    referral = (Referral.objects.select_for_update()
                .filter(referred=customer, status=ReferralStatus.PENDING).first())
    if not referral:
        return None
    amount = to_money(referral.credit_amount)
    entry = ledger.post(
        source_type=JournalSource.WALLET, actor=actor, source_id=referral.id,
        description=f"Referral credit to {referral.referrer_id}",
        legs=[
            ledger.debit(chart.REFERRAL_EXPENSE, amount, customer_id=referral.referrer_id),
            ledger.credit(chart.CUSTOMER_WALLET, amount, customer_id=referral.referrer_id),
        ])
    referrer = Customer.objects.select_for_update().get(id=referral.referrer_id)
    referrer.wallet_balance = to_money(referrer.wallet_balance + amount)
    referrer.save(update_fields=["wallet_balance", "updated_at"])
    referral.status = ReferralStatus.GRANTED
    referral.journal_entry = entry
    referral.granted_at = timezone.now()
    referral.save(update_fields=["status", "journal_entry", "granted_at", "updated_at"])
    return referral


# ---- Support, notes, secure payout links (Phase 8b) ----------------------
import secrets  # noqa: E402
from datetime import timedelta  # noqa: E402

from . import notifications as _notif  # noqa: E402
from .enums import AuthorType, SupportStatus  # noqa: E402
from .models import CustomerNote, SecureFormLink, SupportMessage, SupportThread  # noqa: E402


def open_support_thread(customer, subject, first_message="", order=None):
    thread = SupportThread.objects.create(customer=customer, subject=subject, order=order)
    if first_message:
        SupportMessage.objects.create(thread=thread, author_type=AuthorType.CUSTOMER,
                                      body=first_message)
    return thread


def add_support_message(thread, *, body, by_staff=None, by_customer=False):
    author_type = AuthorType.STAFF if by_staff else AuthorType.CUSTOMER
    msg = SupportMessage.objects.create(thread=thread, author_type=author_type,
                                        author_staff=by_staff, body=body)
    # a staff reply moves it to 'pending customer'; a customer reply reopens it
    thread.status = SupportStatus.PENDING if by_staff else SupportStatus.OPEN
    thread.save(update_fields=["status", "updated_at"])
    return msg


def issue_payout_update_link(customer, actor=None, ttl_hours=72):
    from django.conf import settings
    link = SecureFormLink.objects.create(
        customer=customer, purpose="update_payout", token=secrets.token_urlsafe(32),
        expires_at=timezone.now() + timedelta(hours=ttl_hours))
    from apps.common.links import site_link
    url = site_link(f"/secure/payout/{link.token}")
    _notif.send_sms(customer.phone, f"Update your Ekatostore payout number securely: {url}")
    return link


@transaction.atomic
def consume_payout_link(token, momo_number):
    from rest_framework.exceptions import ValidationError

    from apps.accounts.services import normalize_phone
    link = SecureFormLink.objects.select_for_update().filter(token=token).first()
    if not link or not link.is_valid():
        raise ValidationError({"token": "This link is invalid or has expired."})
    customer = Customer.objects.select_for_update().get(id=link.customer_id)
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        number = normalize_phone(momo_number)
    except DjangoValidationError as exc:
        raise ValidationError({"momo_number": "Enter a valid phone number."}) from exc
    customer.momo_payout_number = number
    from apps.platform.services import record_audit
    record_audit("payout_number_updated", actor=None, target_type="customer",
                 target_id=customer.id, target_ref=customer.phone,
                 metadata={"via": "secure_link"})
    customer.paystack_recipient_code = ""   # force a fresh recipient on next payout
    customer.save(update_fields=["momo_payout_number", "paystack_recipient_code", "updated_at"])
    link.used_at = timezone.now()
    link.save(update_fields=["used_at", "updated_at"])
    return customer


def add_customer_note(customer, author, body):
    return CustomerNote.objects.create(customer=customer, author=author, body=body)
