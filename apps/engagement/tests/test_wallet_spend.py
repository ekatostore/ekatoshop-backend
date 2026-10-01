from decimal import Decimal

import pytest

from apps.campaigns import services as csvc
from apps.campaigns.models import Campaign, CampaignTier
from apps.common.money import to_money
from apps.finance import services as fin
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.ledger.enums import JournalSource
from apps.orders import services as osvc

pytestmark = pytest.mark.django_db


def fund_wallet(customer, amount):
    """Credit the wallet as a referral grant would (Dr Referral Exp / Cr Wallet)."""
    ledger.post(source_type=JournalSource.WALLET, description="test fund",
                legs=[ledger.debit(chart.REFERRAL_EXPENSE, amount, customer_id=customer.id),
                      ledger.credit(chart.CUSTOMER_WALLET, amount, customer_id=customer.id)])
    customer.wallet_balance = to_money(amount)
    customer.save(update_fields=["wallet_balance"])


def _tier(campaign):
    return campaign.tiers.first().id


def test_partial_wallet_then_cash(referrer, live_campaign):
    fund_wallet(referrer, Decimal("30"))
    order, pay = osvc.checkout(customer=referrer, campaign_id=live_campaign.id,
                               tier_id=_tier(live_campaign), quantity=1, use_wallet=True)
    assert order.wallet_applied == Decimal("30.00")
    assert pay.amount == Decimal("4220.00")          # 4250 - 30 wallet
    referrer.refresh_from_db()
    assert referrer.wallet_balance == Decimal("0.00")   # reserved at checkout
    osvc.confirm_payment(pay.id)
    # escrow held for the full total, funded by cash + wallet
    assert ledger.balance(chart.CUSTOMER_ESCROW, customer_id=referrer.id,
                          order_id=order.id) == Decimal("4250.00")
    assert ledger.balance(chart.CUSTOMER_WALLET, customer_id=referrer.id) == Decimal("0.00")


def test_full_wallet_cover_confirms_without_paystack(referrer, live_campaign):
    fund_wallet(referrer, Decimal("30"))
    cheap = Campaign.objects.create(
        code="CHEAP1", product=live_campaign.product, supplier=live_campaign.supplier,
        category=live_campaign.category, title="Cheap", moq_target=50,
        deadline=live_campaign.deadline, landed_cost_cny="5.00",
        created_by=live_campaign.created_by)
    CampaignTier.objects.create(campaign=cheap, label="S", sequence=1, unit_price_ghs="20.00")
    from apps.accounts.models import StaffUser
    csvc.publish(cheap, StaffUser.objects.first())

    order, pay = osvc.checkout(customer=referrer, campaign_id=cheap.id,
                               tier_id=cheap.tiers.first().id, quantity=1, use_wallet=True)
    assert order.wallet_applied == Decimal("20.00")
    assert pay.channel == "wallet" and pay.amount == Decimal("0.00")
    assert pay.status == "succeeded"                 # confirmed immediately, no Paystack
    order.refresh_from_db()
    assert order.escrow_state == "held"
    referrer.refresh_from_db()
    assert referrer.wallet_balance == Decimal("10.00")   # 30 - 20


def test_refund_returns_wallet_portion(referrer, live_campaign):
    fund_wallet(referrer, Decimal("30"))
    order, pay = osvc.checkout(customer=referrer, campaign_id=live_campaign.id,
                               tier_id=_tier(live_campaign), quantity=1, use_wallet=True)
    osvc.confirm_payment(pay.id)
    order.refresh_from_db()
    refund = fin.cancel_order(order, referrer)
    referrer.refresh_from_db()
    assert referrer.wallet_balance == Decimal("30.00")     # wallet portion returned
    assert refund.amount == Decimal("4220.00")             # only cash is paid out
    assert ledger.balance(chart.REFUNDS_PAYABLE, refund_id=refund.id) == Decimal("4220.00")
    assert ledger.balance(chart.CUSTOMER_WALLET, customer_id=referrer.id) == Decimal("30.00")


def test_wallet_applied_via_checkout_api(api, referrer, live_campaign):
    from apps.engagement.tests.test_wallet_spend import fund_wallet
    fund_wallet(referrer, Decimal("30"))
    api.force_authenticate(user=referrer)
    r = api.post("/api/v1/shop/orders/", {
        "campaign_id": str(live_campaign.id), "tier_id": str(live_campaign.tiers.first().id),
        "quantity": 1, "use_wallet": True, "region": "Greater Accra"}, format="json")
    assert r.status_code == 201
    from apps.orders.models import Order
    o = Order.objects.get(id=r.data["order"]["id"])
    assert o.wallet_applied == Decimal("30.00")
