"""Customer protections: the protected payout number (verified wallet + code, 48h hold,
name check, alerts), 'Lock my account', wallet spending frozen when locked, 3-wallet cap,
new-device sign-in alerts."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from django.utils import timezone

from apps.accounts import payout
from apps.accounts.models import Customer, CustomerSession
from apps.orders.models import SavedMomo


@pytest.fixture
def texts(monkeypatch):
    sent = []
    monkeypatch.setattr("apps.accounts.payout._sms", lambda phone, text: sent.append((phone, text)))
    return sent


@pytest.fixture
def ama(db):
    return Customer.objects.create_customer(phone="0245517701", full_name="Ama Mensah",
                                            momo_payout_number="+233245517701")


@pytest.mark.django_db
def test_a_new_payout_number_is_held_and_the_old_number_is_told(ama, texts):
    payout.set_payout_number(ama, "+233209998877", via="account", account_name="AMA MENSAH")
    ama.refresh_from_db()
    assert ama.payout_hold_until > timezone.now() + timedelta(hours=47)
    assert payout.usable_payout_number(ama) is None                      # nothing paid for 48 hours
    assert any(p == "+233245517701" and "Lock your account" in t for p, t in texts)
    ama.payout_hold_until = timezone.now() - timedelta(minutes=1)
    ama.save(update_fields=["payout_hold_until"])
    assert payout.usable_payout_number(ama) == "+233209998877"


@pytest.mark.django_db
def test_a_name_mismatch_needs_review(ama, texts):
    payout.set_payout_number(ama, "+233209998877", via="account", account_name="KWAME BOATENG")
    ama.refresh_from_db()
    assert ama.payout_needs_review and payout.usable_payout_number(ama) is None


@pytest.mark.django_db
def test_self_service_needs_a_verified_wallet_and_the_code(api, ama, texts, monkeypatch):
    monkeypatch.setattr("apps.accounts.customer_security.send_code", lambda *a, **k: 30)
    w = SavedMomo.objects.create(customer=ama, phone="+233209998877", provider="mtn", account_name="Ama Mensah")
    api.force_authenticate(user=ama)
    assert api.post("/api/v1/shop/payout-number/start/", {"wallet_id": str(w.id)}, format="json").status_code == 400
    w.verified_at = timezone.now()
    w.save(update_fields=["verified_at"])
    assert api.post("/api/v1/shop/payout-number/start/", {"wallet_id": str(w.id)}, format="json").status_code == 200
    r = api.post("/api/v1/shop/payout-number/confirm/", {"wallet_id": str(w.id), "code": "000000"}, format="json")
    assert r.status_code == 400                                          # wrong code

    from apps.accounts.services import OTPResult
    monkeypatch.setattr("apps.accounts.services.verify_otp", lambda *a, **k: OTPResult.OK)
    r = api.post("/api/v1/shop/payout-number/confirm/", {"wallet_id": str(w.id), "code": "123456"}, format="json")
    assert r.status_code == 200 and r.json()["hold_until"]
    ama.refresh_from_db()
    assert ama.momo_payout_number == "+233209998877"


@pytest.mark.django_db
def test_lock_link_signs_out_everywhere_and_freezes_money(api, ama, held_order):
    CustomerSession.objects.create(customer=ama, token_hash="x" * 64, expires_at=timezone.now() + timedelta(days=1))
    token = parse_qs(urlparse(payout.lock_url(ama)).query)["t"][0]
    r = api.post("/api/v1/shop/security/lock/", {"token": token}, format="json")
    assert r.status_code == 200
    ama.refresh_from_db()
    assert ama.payouts_frozen and not CustomerSession.objects.filter(customer=ama, revoked_at__isnull=True).exists()
    assert api.post("/api/v1/shop/security/lock/", {"token": "forged"}, format="json").status_code == 400

    from rest_framework.exceptions import ValidationError

    from apps.orders import services as order_services
    c, _o, _cust = held_order
    ama.wallet_balance = 100
    ama.save(update_fields=["wallet_balance"])
    with pytest.raises(ValidationError):
        order_services.checkout(customer=ama, campaign_id=c.id, tier_id=c.tiers.first().id, quantity=1, use_wallet=True)


@pytest.mark.django_db
def test_at_most_three_saved_wallets(ama):
    from rest_framework.exceptions import ValidationError

    from apps.orders.methods import start_momo
    for n in ("+233201111111", "+233202222222", "+233203333333"):
        SavedMomo.objects.create(customer=ama, phone=n, provider="mtn")
    with pytest.raises(ValidationError):
        start_momo(ama, "0244444444")


@pytest.mark.django_db
def test_new_device_sign_in_alert(ama, texts):
    later = timezone.now() + timedelta(days=1)
    CustomerSession.objects.create(customer=ama, token_hash="a" * 64, user_agent="Chrome/Android", expires_at=later)
    same = CustomerSession.objects.create(customer=ama, token_hash="b" * 64, user_agent="Chrome/Android", expires_at=later)
    assert payout.alert_new_device(ama, same) is False
    new = CustomerSession.objects.create(customer=ama, token_hash="c" * 64, user_agent="Safari/iPhone", expires_at=later)
    assert payout.alert_new_device(ama, new) is True and "Lock your account" in texts[-1][1]
