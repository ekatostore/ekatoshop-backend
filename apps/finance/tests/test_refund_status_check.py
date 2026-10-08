"""A refund stays "processing" until Paystack's webhook confirms it. If that webhook is
missed, "Check with Paystack" (and the hourly check) asks Paystack and applies the answer
through the same paths the webhooks use."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.finance import enums, services
from apps.finance.models import Refund


@pytest.fixture
def processing_refund(held_order, owner, monkeypatch):
    """A card/MoMo-paid order refunded back to its source, sent to Paystack, no webhook yet."""
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund", lambda **k: {"id": 555, "status": "pending"})
    monkeypatch.setattr("apps.notifications.api.queue_direct", lambda *a, **k: (None, True))
    _c, order, _cust = held_order
    refund = services.queue_refund(order, actor=owner, reason="cancelled")
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    assert refund.status == enums.RefundStatus.PROCESSING
    return refund


@pytest.mark.django_db
def test_paystack_says_processed_so_the_refund_completes(processing_refund, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.fetch_refund", lambda rid: {"id": rid, "status": "processed"})
    out = services.check_refund_with_paystack(processing_refund.id)
    assert out["status"] == enums.RefundStatus.COMPLETED and out["parts"][0]["paystack"] == "processed"


@pytest.mark.django_db
def test_paystack_says_failed_so_it_can_be_resolved(processing_refund, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.fetch_refund", lambda rid: {"id": rid, "status": "failed"})
    assert services.check_refund_with_paystack(processing_refund.id)["status"] == enums.RefundStatus.FAILED


@pytest.mark.django_db
def test_paystack_unreachable_leaves_it_processing(processing_refund, monkeypatch):
    def boom(rid):
        raise ConnectionError("down")
    monkeypatch.setattr("apps.finance.paystack_transfers.fetch_refund", boom)
    out = services.check_refund_with_paystack(processing_refund.id)
    assert out["status"] == enums.RefundStatus.PROCESSING and out["parts"][0]["paystack"] == "couldn't check"


@pytest.mark.django_db
def test_hourly_check_only_takes_refunds_stuck_over_an_hour(processing_refund, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.fetch_refund", lambda rid: {"id": rid, "status": "processed"})
    assert services.check_processing_refunds() == 0                       # just sent: left alone
    Refund.objects.filter(id=processing_refund.id).update(updated_at=timezone.now() - timedelta(hours=2))
    assert services.check_processing_refunds() == 1
    processing_refund.refresh_from_db()
    assert processing_refund.status == enums.RefundStatus.COMPLETED


@pytest.mark.django_db
def test_ops_button_endpoint(api, owner, processing_refund, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.fetch_refund", lambda rid: {"id": rid, "status": "processing"})
    api.force_authenticate(user=owner)
    r = api.post(f"/api/v1/finance/refunds/{processing_refund.id}/check-status/")
    assert r.status_code == 200 and r.json()["status"] == "processing" and r.json()["parts"][0]["paystack"] == "processing"
