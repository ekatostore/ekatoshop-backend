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


@shared_task
def process_refund_now(refund_id):
    """Instant refund after a cancellation (queued just now, passed the rules)."""
    from .models import Refund
    r = Refund.objects.filter(id=refund_id, status="queued", held_for_review=False).first()
    if r is not None:
        services.process_refund(r.id, None)


@shared_task
@scheduled_once(3000)
def check_paystack_balance():
    """Hourly: alert Finance when the Paystack balance can't cover instant refunds."""
    return services.check_paystack_balance()


@shared_task
@scheduled_once(21600)
def check_unmatched_manual_payments():
    """Daily 10:00: manual payments with no matching deposit -> Finance alert."""
    return len(services.check_unmatched_manual_payments())


@shared_task
@scheduled_once(3000)
def check_refund_spike():
    return services.check_refund_spike()


@shared_task
def finalize_cancellation(order_id):
    from .cancellations import finalize
    finalize(order_id)


@shared_task
@scheduled_once(50)
def sweep_cancellations():
    """Every minute: cancellations whose undo window has passed (if the task above missed)."""
    from .cancellations import sweep
    return sweep()


@shared_task(name="apps.finance.tasks.check_processing_refunds")
def check_processing_refunds():
    """Hourly safety net for missed Paystack webhooks (refunds stuck in "processing")."""
    return services.check_processing_refunds()

