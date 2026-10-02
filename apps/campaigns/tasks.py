"""Celery tasks for the campaign lifecycle."""
from celery import shared_task

from apps.common.scheduling import scheduled_once

from . import services


@shared_task
@scheduled_once(240)
def close_due_campaigns_task():
    return services.close_due_campaigns()
