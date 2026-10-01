"""Celery tasks for the campaign lifecycle."""
from celery import shared_task

from . import services


@shared_task
def close_due_campaigns_task():
    return services.close_due_campaigns()
