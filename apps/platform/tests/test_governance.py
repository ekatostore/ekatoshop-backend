from decimal import Decimal

import pytest
from django.db import Error, transaction

from apps.campaigns import services as csvc
from apps.platform import services
from apps.platform.models import AuditLog
from apps.platform.tests.conftest import paid_order

pytestmark = pytest.mark.django_db


def test_settings_layer_defaults_and_override(owner):
    assert services.get_setting("campaign", "max_extensions") == 1     # code default
    services.set_settings("campaign", {"max_extensions": 3}, actor=owner)
    assert services.get_setting("campaign", "max_extensions") == 3     # DB override
    # unrelated keys still come from defaults
    assert services.get_setting("campaign", "default_window_days") == 14
    # the change is audited
    assert AuditLog.objects.filter(action="settings_changed", target_ref="campaign").exists()


def test_config_as_data_drives_extension_limit(owner, campaign_factory):
    services.set_settings("campaign", {"extension_limit": 2}, actor=owner)  # legacy name still honoured
    c = campaign_factory("G100", moq=50)
    base = c.deadline
    csvc.extend_deadline(c, base + __import__("datetime").timedelta(days=1), owner)
    csvc.extend_deadline(c, base + __import__("datetime").timedelta(days=2), owner)
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):        # 3rd exceeds the settings-driven limit of 2
        csvc.extend_deadline(c, base + __import__("datetime").timedelta(days=3), owner)


def test_audit_log_is_append_only():
    a = services.record_audit("test.action", target_type="x", target_ref="ref1")
    with pytest.raises((Error, RuntimeError)), transaction.atomic():   # model guard first
        a.action = "tampered"
        a.save(update_fields=["action"])
    with pytest.raises(Error), transaction.atomic():                 # DB trigger
        AuditLog.objects.filter(id=a.id).delete()


def test_release_saga_writes_audit(owner, campaign_factory):
    from apps.fulfillment import services as fsvc
    c = campaign_factory("G200", moq=1)
    paid_order(c)                               # meets MOQ -> target_met
    c.refresh_from_db()
    fsvc.release_and_issue_po(c.id, owner)
    entry = AuditLog.objects.filter(action="release_and_issue_po").first()
    assert entry is not None and entry.actor_id == owner.id


def test_financial_summary_reflects_escrow(campaign_factory):
    c = campaign_factory("G300", moq=50)
    paid_order(c)                               # 4250 held
    summary = services.financial_summary()
    assert summary["escrow_held"] == Decimal("4250.00")
    assert summary["cash_paystack"] == Decimal("4250.00")
    # cover is exactly 1.0 (cash == liability), below the 1.05 buffer -> not OK
    assert summary["float_cover_ratio"] == Decimal("1")
    assert summary["float_ok"] is False
