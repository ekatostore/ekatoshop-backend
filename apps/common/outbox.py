"""Transactional outbox helper. Call emit() inside the triggering transaction."""
from .models import OutboxEvent


def emit(topic, payload):
    return OutboxEvent.objects.create(topic=topic, payload=payload)
