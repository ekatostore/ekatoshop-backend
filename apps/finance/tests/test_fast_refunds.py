"""Fast refunds: instant up to the limit, held for review above it or on a risk rule;
safe multi-part sending (a failed call never makes a retry pay a part twice); optional
wallet refund; low-balance alert."""
import secrets
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.finance import enums, services
from apps.finance.models import Refund, Transfer
from apps.orders.models import Payment
from apps.platform.models import AuditLog, Setting


def _settings(**refund):
    Setting.objects.update_or_create(group="refund", defaults={"payload": refund})


@pytest.fixture
def paystack(monkeypatch):
    seen = {"refund": [], "fail_on": set()}

    def create_refund(**kw):
        seen["refund"].append(kw)
        if len(seen["refund"]) in seen["fail_on"]:
            raise RuntimeError("boom")
        return {"id": len(seen["refund"])}
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund", create_refund)
    return seen


@pytest.mark.django_db
def test_under_the_limit_is_sent_at_once(held_order, paystack, django_capture_on_commit_callbacks):
    _settings(instant_limit=100000)
    _c, order, cust = held_order
    with django_capture_on_commit_callbacks(execute=True):
        refund = services.cancel_order(order, cust)
    refund.refresh_from_db()
    assert not refund.held_for_review
    assert refund.status == enums.RefundStatus.PROCESSING and paystack["refund"]   # no 09:00 wait


@pytest.mark.django_db
def test_over_the_limit_is_held_until_staff_approve(held_order, owner, paystack, django_capture_on_commit_callbacks):
    _settings(instant_limit=2000)                       # the order is GHS 8,500
    _c, order, cust = held_order
    with django_capture_on_commit_callbacks(execute=True):
        refund = services.cancel_order(order, cust)
    refund.refresh_from_db()
    assert refund.held_for_review and "instant limit" in refund.review_reason
    assert refund.status == enums.RefundStatus.QUEUED and not paystack["refund"]
    with pytest.raises(Exception):
        services.process_refund(refund.id, None)        # never sent automatically
    services.run_refund_batch(owner)
    refund.refresh_from_db()
    assert refund.status == enums.RefundStatus.QUEUED   # the batch skips it too

    services.process_refund(refund.id, owner)           # staff processing = the approval
    refund.refresh_from_db()
    assert not refund.held_for_review and refund.status == enums.RefundStatus.PROCESSING
    assert AuditLog.objects.filter(action="refund_review_approved", target_ref=refund.code).exists()


@pytest.mark.django_db
def test_many_refunds_in_30_days_are_held(held_order, owner):
    _settings(instant_limit=100000, review_after_refunds=1)
    _c, order, cust = held_order
    refund = services.cancel_order(order, cust)
    assert refund.held_for_review and "30 days" in refund.review_reason


@pytest.mark.django_db
def test_a_failed_call_never_makes_a_retry_pay_twice(held_order, owner, paystack):
    _c, order, _cust = held_order
    first = order.payments.get(status="succeeded")
    first.amount = Decimal("5000.00")
    first.save(update_fields=["amount"])
    Payment.objects.create(order=order, amount=order.total_amount - Decimal("5000.00"), status="succeeded",
                           paystack_reference=f"eks_{secrets.token_hex(12)}", idempotency_key=secrets.token_hex(16),
                           paid_at=timezone.now())
    refund = services.queue_refund(order, actor=owner, reason="test")
    paystack["fail_on"] = {2}                           # the second part's call fails
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    parts = Transfer.objects.filter(split_refund=refund).order_by("created_at")
    assert [p.status for p in parts] == ["pending", "failed"]     # the first part is kept, not rolled back
    assert refund.status == enums.RefundStatus.FAILED and refund.failure_code == "provider_unavailable"

    paystack["fail_on"] = set()
    services.process_refund(refund.id, owner)                       # the retry
    sent_refs = [c["transaction_reference"] for c in paystack["refund"]]
    assert sum(1 for r in sent_refs if r == parts[0].source_payment.paystack_reference) == 1   # never twice
    assert services.refund_outstanding(refund) == 0


@pytest.mark.django_db
def test_wallet_refund_only_when_allowed(held_order):
    _c, order, cust = held_order
    _settings(destination="original_only", instant_limit=100000)
    assert services.cancel_order(order, cust, to_wallet=True).status == enums.RefundStatus.QUEUED


@pytest.mark.django_db
def test_wallet_refund_is_instant_when_allowed(held_order):
    _c, order, cust = held_order
    _settings(destination="original_or_wallet")
    refund = services.cancel_order(order, cust, to_wallet=True)
    cust.refresh_from_db()
    assert refund.status == enums.RefundStatus.COMPLETED and cust.wallet_balance >= order.total_amount


@pytest.mark.django_db
def test_low_balance_alerts_once_a_day(monkeypatch):
    from django.core.cache import cache
    cache.clear()
    alerts = []
    monkeypatch.setattr("apps.finance.paystack_transfers.ghs_balance", lambda: Decimal("120.00"))
    monkeypatch.setattr("apps.notifications.staff_alerts.paystack_low_balance", lambda b, f: alerts.append(b))
    services.check_paystack_balance()
    services.check_paystack_balance()
    assert alerts == [Decimal("120.00")]
