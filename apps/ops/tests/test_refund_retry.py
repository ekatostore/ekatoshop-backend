"""The automatic refund retry: one job, one rule set - and a guard against duplicate beat keys."""
import ast
import importlib
import pathlib
from datetime import timedelta

import pytest
from django.conf import settings
from django.utils import timezone

from apps.finance import services as fin
from apps.finance.models import Refund
from apps.notifications.tests.conftest import paid_order

TEMPORARY = "Provider unavailable, try again"
PERMANENT = "Account not registered for mobile money"


def _failed(campaign_factory, customer_factory, owner, *, code, phone, reason):
    c = campaign_factory(code, moq=10)
    cust = customer_factory(phone)
    refund = fin.cancel_order(paid_order(cust, c), cust)
    fin.process_refund(refund.id, owner)
    refund.refresh_from_db()
    fin.fail_refund(refund.transfer.reference, reason=reason)
    # its retry time (payout_retry_hours after the last attempt) has passed
    Refund.objects.filter(id=refund.id).update(last_attempt_at=timezone.now() - timedelta(days=3))
    refund.refresh_from_db()
    return refund


@pytest.mark.django_db
def test_temporary_failure_is_retried_once_its_time_has_passed(campaign_factory, customer_factory, owner):
    r = _failed(campaign_factory, customer_factory, owner, code="RT01", phone="0245670001", reason=TEMPORARY)
    assert r.status == "failed"
    assert fin.retry_failed_refunds() == 1
    r.refresh_from_db()
    assert r.status == "processing" and r.attempts == 2
    assert fin.retry_failed_refunds() == 0          # it's no longer failed: never sent twice


@pytest.mark.django_db
def test_not_before_its_retry_time(campaign_factory, customer_factory, owner):
    r = _failed(campaign_factory, customer_factory, owner, code="RT02", phone="0245670002", reason=TEMPORARY)
    Refund.objects.filter(id=r.id).update(last_attempt_at=timezone.now())
    assert fin.retry_failed_refunds() == 0


@pytest.mark.django_db
def test_permanent_failure_is_left_for_the_team(campaign_factory, customer_factory, owner):
    r = _failed(campaign_factory, customer_factory, owner, code="RT03", phone="0245670003", reason=PERMANENT)
    assert fin.retry_failed_refunds() == 0
    r.refresh_from_db()
    assert r.status == "failed" and r.attempts == 1


@pytest.mark.django_db
def test_refund_taken_over_by_staff_is_never_auto_retried(campaign_factory, customer_factory, owner):
    """A new payout number waiting for a second approver must not be bypassed by the retry job."""
    r = _failed(campaign_factory, customer_factory, owner, code="RT04", phone="0245670004", reason=TEMPORARY)
    Refund.objects.filter(id=r.id).update(resolution="manual_number", pending_number="0241234567")
    assert fin.retry_failed_refunds() == 0
    Refund.objects.filter(id=r.id).update(resolution="retry", pending_number="")
    assert fin.retry_failed_refunds() == 0          # any staff resolution: staff own it now


def test_old_entry_points_use_the_same_rules(monkeypatch):
    calls = []
    monkeypatch.setattr(fin, "retry_failed_refunds", lambda actor=None: calls.append(actor) or 0)
    from apps.engagement.support import retry_failed_job
    from apps.notifications.tasks import retry_failed_refunds_task
    retry_failed_job()
    retry_failed_refunds_task()
    assert calls == [None, None]


def test_beat_schedule_has_unique_keys_and_one_refund_retry():
    # Read the source: once Python builds the dict, a repeated key has already
    # silently replaced the earlier one (how the finance retry was lost).
    src = pathlib.Path(importlib.import_module("config.settings.base").__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    schedule = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", "") == "CELERY_BEAT_SCHEDULE" for t in n.targets))
    keys = [k.value for k in schedule.keys]
    assert len(keys) == len(set(keys)), f"duplicate beat keys: {sorted({k for k in keys if keys.count(k) > 1})}"
    retry_tasks = [v["task"] for v in settings.CELERY_BEAT_SCHEDULE.values() if "retry_failed_refunds" in v["task"]]
    assert retry_tasks == ["apps.finance.tasks.retry_failed_refunds"]
