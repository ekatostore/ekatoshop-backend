"""Celery tasks for the refund SLA engine (idempotent, resumable)."""
from celery import shared_task

from . import services


@shared_task
def daily_refund_batch():
    return services.run_refund_batch(actor=None).id


@shared_task
def retry_failed_refunds():
    return services.retry_failed_refunds(actor=None)


@shared_task
def escalate_overdue_refunds():
    return services.escalate_overdue_refunds()
