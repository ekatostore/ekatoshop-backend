"""Stage 5b: proof of delivery (handover code), checkout step-up on new devices,
customer details masked in Ops for roles that don't need them, data download and
account deletion."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import Customer, CustomerSession
from apps.orders import handover


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr("apps.notifications.api.queue_direct", lambda *a, **k: (None, True))
    monkeypatch.setattr("apps.accounts.customer_security.send_code", lambda *a, **k: 30)


@pytest.mark.django_db
def test_delivered_only_with_the_buyers_code(held_order, owner, quiet):
    _c, order, _cust = held_order
    handover.make_ready([order.id])
    order.refresh_from_db()
    assert len(order.handover_code) == 6 and order.status != "delivered"
    with pytest.raises(ValidationError):
        handover.hand_over(order.id, "000000" if order.handover_code != "000000" else "111111", owner)
    order.refresh_from_db()
    assert order.status != "delivered" and order.handover_attempts == 1
    handover.hand_over(order.id, order.handover_code, owner)
    order.refresh_from_db()
    assert order.status == "delivered" and order.handed_over_by_id == owner.id and order.delivered_at


@pytest.mark.django_db
def test_five_wrong_codes_stop_the_handover(held_order, owner, quiet):
    _c, order, _cust = held_order
    handover.make_ready([order.id])
    order.refresh_from_db()
    wrong = "000000" if order.handover_code != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(ValidationError):
            handover.hand_over(order.id, wrong, owner)
    with pytest.raises(ValidationError):
        handover.hand_over(order.id, order.handover_code, owner)       # even the right one, now
    order.refresh_from_db()
    assert order.status != "delivered"


@pytest.mark.django_db
def test_new_device_checkout_needs_a_code(held_order):
    from apps.accounts.stepup import needs_step_up
    from apps.engagement.models import CustomerAddress
    _c, _o, cust = held_order
    later = timezone.now() + timedelta(days=30)
    old = CustomerSession.objects.create(customer=cust, token_hash="o" * 64, user_agent="Chrome/Android", expires_at=later)
    CustomerSession.objects.filter(id=old.id).update(created_at=timezone.now() - timedelta(days=60))
    old.refresh_from_db()                                              # now 60 days old
    new = CustomerSession.objects.create(customer=cust, token_hash="n" * 64, user_agent="Safari/iPhone", expires_at=later)
    fresh = CustomerAddress.objects.create(customer=cust, line1="1 New Rd", city="Accra", region="Greater Accra")
    assert needs_step_up(cust, new, address=fresh)                     # new device + new address
    cust.wallet_balance = Decimal("600")
    assert needs_step_up(cust, new, use_wallet=True)                   # new device + big wallet spend
    assert not needs_step_up(cust, old, address=fresh)                 # their usual device
    new.step_up_at = timezone.now()
    assert not needs_step_up(cust, new, address=fresh)                 # confirmed: trusted 24h


@pytest.mark.django_db
def test_customer_details_masked_for_finance(api, owner, staff_factory):
    c = Customer.objects.create_customer(phone="0245517705", full_name="Akua", email="akua@example.com")
    api.force_authenticate(user=staff_factory("fin5@ekatostore.com", "Finance"))
    seen = api.get(f"/api/v1/engagement/customers/{c.id}/").json()
    assert seen["phone"] != c.phone and "•" in seen["phone"] and seen["email"].startswith("a•••@")
    api.force_authenticate(user=owner)
    assert api.get(f"/api/v1/engagement/customers/{c.id}/").json()["phone"] == c.phone


@pytest.mark.django_db
def test_download_and_delete_my_account(api, held_order, quiet, monkeypatch):
    _c, _o, busy = held_order
    api.force_authenticate(user=busy)
    assert api.post("/api/v1/shop/account/delete/start/").status_code == 409     # an order is open

    c = Customer.objects.create_customer(phone="0245517706", full_name="Kwesi", email="k@example.com")
    api.force_authenticate(user=c)
    data = api.get("/api/v1/shop/account/export/").json()
    assert data["profile"]["phone"] == c.phone
    assert api.post("/api/v1/shop/account/delete/start/").status_code == 200

    from apps.accounts.services import OTPResult
    monkeypatch.setattr("apps.accounts.services.verify_otp", lambda *a, **k: OTPResult.OK)
    assert api.post("/api/v1/shop/account/delete/confirm/", {"code": "123456"}, format="json").status_code == 200
    c.refresh_from_db()
    assert c.full_name == "Deleted customer" and c.phone.startswith("del-") and c.is_suspended and not c.email
