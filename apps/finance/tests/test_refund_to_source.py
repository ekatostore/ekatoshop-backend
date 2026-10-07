"""Refunds go back exactly where the money came from - never to a profile or login
number. Exceptions (e.g. cash) wait for an Owner-approved destination."""
import pytest

from apps.finance import enums, services
from apps.finance.models import Refund, Transfer
from apps.orders import services as order_services
from apps.orders.models import Payment


@pytest.fixture
def calls(monkeypatch):
    seen = {"refund": [], "recipient": [], "transfer": []}
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund",
                        lambda **kw: seen["refund"].append(kw) or {"id": len(seen["refund"])})
    monkeypatch.setattr("apps.finance.paystack_transfers.create_transfer_recipient",
                        lambda **kw: seen["recipient"].append(kw) or f"RCP_{len(seen['recipient'])}")
    monkeypatch.setattr("apps.finance.paystack_transfers.initiate_transfer",
                        lambda **kw: seen["transfer"].append(kw) or {"transfer_code": f"TRF_{len(seen['transfer'])}"})
    return seen


def _refund(order, owner):
    return services.queue_refund(order, actor=owner, reason="test")


@pytest.mark.django_db
def test_paystack_payment_goes_back_to_that_payment(held_order, owner, calls):
    _c, order, cust = held_order
    refund = services.process_refund(_refund(order, owner).id, owner)
    pay = order.payments.get(status="succeeded")
    assert calls["refund"] and calls["refund"][0]["transaction_reference"] == pay.paystack_reference
    assert not calls["recipient"]                                    # no MoMo transfer at all
    assert refund.status == enums.RefundStatus.PROCESSING


@pytest.mark.django_db
def test_staff_recorded_momo_goes_back_to_the_paying_number(owner, calls, held_order):
    c, _o, _cust = held_order
    from apps.accounts.models import Customer
    buyer = Customer.objects.create_customer(phone="0245517700", full_name="Kofi", momo_payout_number="0501112222")
    order, _pay = order_services.checkout(customer=buyer, campaign_id=c.id, tier_id=c.tiers.first().id,
                                          quantity=1, create_payment=False, placed_via="staff")
    order_services.record_manual_payment(order, owner, payer_phone="+233209998877")
    order.refresh_from_db()
    refund = services.process_refund(_refund(order, owner).id, owner)
    assert calls["recipient"][0]["account_number"] == "+233209998877"   # the paying number
    assert calls["recipient"][0]["account_number"] not in (buyer.phone, buyer.momo_payout_number)
    assert refund.status == enums.RefundStatus.PROCESSING
    buyer.refresh_from_db()
    assert not buyer.paystack_recipient_code                           # nothing cached on the profile


@pytest.mark.django_db
def test_cash_waits_for_an_owner_approved_destination(owner, calls, held_order):
    c, _o, cust = held_order
    order, _pay = order_services.checkout(customer=cust, campaign_id=c.id, tier_id=c.tiers.first().id,
                                          quantity=1, create_payment=False, placed_via="staff")
    order_services.record_manual_payment(order, owner, channel="cash")
    order.refresh_from_db()
    refund = services.process_refund(_refund(order, owner).id, owner)
    assert refund.status == enums.RefundStatus.FAILED and refund.failure_code == services.NEEDS_DESTINATION
    assert not calls["recipient"] and not calls["refund"]                # nothing sent, nothing guessed
    from apps.engagement.support import retry_at
    assert retry_at(refund) is None                                      # never auto-retried

    # An Owner approves a number: it applies to THIS refund only.
    services.resolve_refund(refund.id, "manual_number", owner, new_number="0241234567")
    refund.refresh_from_db()
    cust.refresh_from_db()
    assert refund.payout_number == "+233241234567"
    assert cust.momo_payout_number != "+233241234567"                    # the profile is untouched
    assert calls["recipient"][-1]["account_number"] == "+233241234567"   # an Owner's resolve sends it at once


@pytest.mark.django_db
def test_only_an_owner_can_set_a_new_refund_number(owner, staff_factory, calls, held_order):
    _c, order, _cust = held_order
    refund = _refund(order, owner)
    Refund.objects.filter(id=refund.id).update(status=enums.RefundStatus.FAILED, failure_code=services.NEEDS_DESTINATION)
    finance = staff_factory("fin@ekatostore.com", "Finance")
    services.resolve_refund(refund.id, "manual_number", finance, new_number="0241234567")
    refund.refresh_from_db()
    assert refund.pending_number and not refund.payout_number            # waits for the Owner
    with pytest.raises(Exception):
        services.approve_pending_number(refund.id, finance)


@pytest.mark.django_db
def test_recorded_momo_paying_number_is_optional_but_checked(api, owner, held_order):
    c, _o, cust = held_order
    order, _pay = order_services.checkout(customer=cust, campaign_id=c.id, tier_id=c.tiers.first().id,
                                          quantity=1, create_payment=False, placed_via="staff")
    api.force_authenticate(user=owner)
    url = f"/api/v1/orders/{order.id}/record-payment/"
    r = api.post(url, {"channel": "mobile_money", "payer_phone": "not a number"}, format="json")
    assert r.status_code == 400 and "payer_phone" in r.content.decode()      # given -> must be valid
    r = api.post(url, {"channel": "mobile_money", "payer_phone": "020 999 8877"}, format="json")
    assert r.status_code == 201
    assert Payment.objects.get(order=order, is_manual=True).payer_phone == "+233209998877"
