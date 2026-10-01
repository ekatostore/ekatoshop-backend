from decimal import Decimal

import pytest

from apps.engagement import services
from apps.engagement.enums import ReferralStatus
from apps.engagement.models import Referral
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.orders import services as osvc

pytestmark = pytest.mark.django_db


def _paid_order(customer, campaign, qty=1):
    order, pay = osvc.checkout(customer=customer, campaign_id=campaign.id,
                               tier_id=campaign.tiers.first().id, quantity=qty)
    osvc.confirm_payment(pay.id)
    return order


def test_record_referral_creates_pending(referrer, referred):
    r = services.record_referral(referrer.referral_code, referred)
    assert r.status == ReferralStatus.PENDING
    assert r.credit_amount == Decimal("30")


def test_no_self_or_unknown_referral(referrer):
    assert services.record_referral(referrer.referral_code, referrer) is None  # self
    assert services.record_referral("NOPE1234", referrer) is None              # unknown


def test_referral_granted_on_first_paid_order(referrer, referred, live_campaign):
    services.record_referral(referrer.referral_code, referred)
    _paid_order(referred, live_campaign)          # triggers grant hook in confirm_payment
    referrer.refresh_from_db()
    referral = Referral.objects.get(referred=referred)
    assert referral.status == ReferralStatus.GRANTED
    assert referrer.wallet_balance == Decimal("30.00")
    assert ledger.balance(chart.CUSTOMER_WALLET, customer_id=referrer.id) == Decimal("30.00")
    assert ledger.balance(chart.REFERRAL_EXPENSE) == Decimal("30.00")


def test_referral_grant_is_idempotent(referrer, referred, live_campaign):
    services.record_referral(referrer.referral_code, referred)
    _paid_order(referred, live_campaign)
    _paid_order(referred, live_campaign)          # second order -> no double grant
    referrer.refresh_from_db()
    assert referrer.wallet_balance == Decimal("30.00")


def test_wallet_and_referral_endpoints(api, referrer, referred, live_campaign):
    services.record_referral(referrer.referral_code, referred)
    _paid_order(referred, live_campaign)
    referrer.refresh_from_db()
    api.force_authenticate(user=referrer)
    w = api.get("/api/v1/shop/wallet/")
    assert w.status_code == 200 and w.data["balance"] == "30.00"
    assert len(w.data["transactions"]) == 1
    r = api.get("/api/v1/shop/referrals/")
    assert r.data["credit_earned"] == "30.00" and r.data["referral_code"] == referrer.referral_code
