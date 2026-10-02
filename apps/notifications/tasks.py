"""Celery task to drain the transactional outbox into notifications."""
from celery import shared_task

from apps.common.scheduling import scheduled_once

from .engine import drain_outbox, send_queued


@shared_task
@scheduled_once(50)
def drain_outbox_task(limit=200):
    """Runs on the existing beat schedule: turn outbox events into sends, then
    deliver directly-queued rows (nudges, staff messages, due scheduled sends)."""
    return {"processed": drain_outbox(limit=limit), "dispatched": send_queued(limit=limit)}



@shared_task
@scheduled_once(21600)
def po_overdue_alerts_task():
    from .staff_alerts import po_overdue_job
    return po_overdue_job()


@shared_task
@scheduled_once(21600)
def float_cover_alert_task():
    from .staff_alerts import float_cover_job
    return float_cover_job()


@shared_task
@scheduled_once(21600)
def purge_staff_alerts_task():
    from .staff_alerts import purge_job
    return purge_job()



@shared_task
@scheduled_once(21600)
def expire_product_requests_task():
    from apps.engagement.requests import expire_job
    return expire_job()



@shared_task
def retry_failed_refunds_task():
    """Not scheduled any more - kept so a job already queued under this name
    still runs. The retry is apps.finance.tasks.retry_failed_refunds."""
    from apps.finance import services as fin
    return fin.retry_failed_refunds(actor=None)
