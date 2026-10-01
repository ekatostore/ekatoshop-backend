"""Shared abstract base models."""
import uuid

from django.db import models


class TimeStampedUUIDModel(models.Model):
    """UUID primary key + created/updated timestamps.

    The project convention: internal PK is a UUID; human-facing business
    codes (KG-, PO-, RF- ...) are separate unique fields on each model.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("-created_at",)


class OutboxEvent(TimeStampedUUIDModel):
    """
    Transactional outbox. Side effects (notifications, broadcasts) are written
    here inside the same DB transaction as the state change that triggers them,
    then delivered asynchronously (Phase 9). This keeps side effects out of the
    money transaction while guaranteeing they are never lost.
    """

    topic = models.CharField(max_length=60, db_index=True)
    payload = models.JSONField(default=dict)
    processed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        indexes = [models.Index(fields=["processed_at"])]

    def __str__(self):
        return f"{self.topic}{' (done)' if self.processed_at else ''}"


class IdempotencyRecord(TimeStampedUUIDModel):
    """Stored response for an `Idempotency-Key` on a non-create write (e.g.
    change-quantity). A replay with the same scope + key returns the stored
    response instead of repeating the side effects."""

    scope = models.CharField(max_length=80)
    key = models.CharField(max_length=80)
    status_code = models.PositiveSmallIntegerField(default=200)
    response = models.JSONField(default=dict)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["scope", "key"], name="uniq_idempotency_scope_key"),
        ]

    def __str__(self):
        return f"{self.scope}:{self.key}"
