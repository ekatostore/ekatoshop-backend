"""Stage 5a: Ops unlock / approve payout, photo location data stripped on upload,
fraud alerts (payment mismatch, refund spike, staff sign-in failures, scam reports),
anti-scam line on every customer email."""
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.accounts.models import Customer


@pytest.fixture
def alerts(monkeypatch):
    seen = []
    for name in ("payment_mismatch", "refund_spike", "staff_login_failures", "scam_report"):
        monkeypatch.setattr(f"apps.notifications.staff_alerts.{name}",
                            (lambda n: (lambda *a, **k: seen.append(n)))(name))
    cache.clear()
    return seen


@pytest.mark.django_db
def test_ops_can_unlock_and_approve_a_payout_number(api, owner):
    c = Customer.objects.create_customer(phone="0245517702", full_name="Kofi")
    c.payouts_frozen, c.payout_needs_review = True, True
    c.save(update_fields=["payouts_frozen", "payout_needs_review"])
    api.force_authenticate(user=owner)
    detail = api.get(f"/api/v1/engagement/customers/{c.id}/").json()
    assert detail["payouts_frozen"] is True and detail["payout_needs_review"] is True
    assert api.post(f"/api/v1/engagement/customers/{c.id}/unlock/").status_code == 200
    assert api.post(f"/api/v1/engagement/customers/{c.id}/approve-payout/").status_code == 200
    c.refresh_from_db()
    assert not c.payouts_frozen and not c.payout_needs_review


@pytest.mark.django_db
def test_public_photos_are_re_encoded_on_upload(api, monkeypatch):
    seen = {}

    def sign(folder, extra=None):
        seen[folder.split("/")[-2]] = extra or {}
        return {"signature": "x", **(extra or {})}
    monkeypatch.setattr("apps.common.cloudinary.build_upload_signature", sign)
    api.force_authenticate(user=Customer.objects.create_customer(phone="0245517703", full_name="Esi"))
    for purpose in ("reviews", "support"):
        api.post("/api/v1/shop/uploads/sign/", {"purpose": purpose}, format="json")
    assert seen["reviews"].get("transformation", "").startswith("c_limit")      # no EXIF/GPS kept
    assert "transformation" not in seen["support"]                              # PDFs allowed there


@pytest.mark.django_db
def test_payment_mismatch_alerts_finance(held_order, alerts):
    from apps.orders.payments import _amount_mismatch
    _c, order, _cust = held_order
    _amount_mismatch(order.payments.first(), {"amount": 100, "currency": "GHS"})
    assert "payment_mismatch" in alerts


@pytest.mark.django_db
def test_refund_spike_alerts_once(held_order, owner, alerts):
    from apps.finance import services
    from apps.platform.models import Setting
    Setting.objects.update_or_create(group="refund", defaults={"payload": {"spike_alert": 1}})
    _c, order, _cust = held_order
    services.queue_refund(order, actor=owner, reason="test")
    services.check_refund_spike()
    services.check_refund_spike()
    assert alerts.count("refund_spike") == 1


@pytest.mark.django_db
def test_many_failed_staff_sign_ins_alert(owner, alerts):
    from apps.accounts.models import StaffLoginAttempt
    from apps.accounts.security import _maybe_alert_failures
    for _ in range(10):
        StaffLoginAttempt.objects.create(staff=owner, email=owner.email, result="failed_password", at=timezone.now())
    assert _maybe_alert_failures() >= 10 and alerts.count("staff_login_failures") == 1


@pytest.mark.django_db
def test_scam_report_alerts_staff(api, alerts):
    api.force_authenticate(user=Customer.objects.create_customer(phone="0245517704", full_name="Yaw"))
    r = api.post("/api/v1/shop/support/", {"topic": "scam", "body": "Someone on WhatsApp asked me to pay MoMo to 0551234567"},
                 format="json")
    assert r.status_code in (200, 201) and "scam_report" in alerts


def test_every_customer_email_warns_about_scams():
    from apps.common.mailer import footer_for
    assert "personal number" in footer_for("customer").reason
    assert "personal number" in footer_for("customer", "Your refund was sent.").reason
