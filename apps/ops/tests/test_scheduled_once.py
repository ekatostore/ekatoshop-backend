"""Scheduled jobs: one run per tick even when two schedulers overlap during a deploy;
the schedule's history lives in the database (no re-running daily jobs on every deploy)."""
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from apps.common.scheduling import scheduled_once


@override_settings(SCHEDULED_TASK_LOCKS=True)
def test_a_duplicate_within_the_window_is_skipped():
    cache.clear()
    runs = []

    @scheduled_once(50)
    def job():
        runs.append(1)
        return "ran"

    @scheduled_once(50)
    def other_job():
        return "ran"

    assert job() == "ran"
    assert job() == {"skipped": "duplicate"}      # the second scheduler's copy
    assert other_job() == "ran"                   # different jobs don't block each other
    assert runs == [1]


def test_scheduled_jobs_keep_their_names():
    from apps.campaigns.tasks import close_due_campaigns_task
    from apps.finance.tasks import daily_refund_batch
    from apps.notifications.tasks import drain_outbox_task

    names = {t["task"] for t in settings.CELERY_BEAT_SCHEDULE.values()}
    for task in (daily_refund_batch, drain_outbox_task, close_due_campaigns_task):
        assert task.name in names


def test_the_schedule_history_lives_in_the_database():
    assert settings.CELERY_BEAT_SCHEDULER == "django_celery_beat.schedulers:DatabaseScheduler"
    assert "django_celery_beat" in settings.INSTALLED_APPS
