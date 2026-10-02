"""Celery tasks for the refund SLA engine (idempotent, resumable)."""
from celery import shared_task

from apps.common.scheduling import scheduled_once

from . import services


@shared_task
@scheduled_once(21600)
def daily_refund_batch():
    return services.run_refund_batch(actor=None).id


@shared_task
@scheduled_once(3000)
def retry_failed_refunds():
    return services.retry_failed_refunds(actor=None)


@shared_task
@scheduled_once(21600)
def escalate_overdue_refunds():
    return services.escalate_overdue_refunds()
