"""
Notifications (Phase 9): templated, i18n, multi-channel messages driven by the
transactional outbox. Notification is the per-recipient send-log with cost.

Partitioning note: the architecture calls for monthly partitioning of the
send-log; deferred with the other append-only tables (Phase 4 decision). sent_at
is indexed and rows are immutable in practice, so conversion stays mechanical.
"""
import uuid
from django.db import models
from django.conf import settings
from django.utils import timezone

from apps.common.models import TimeStampedUUIDModel

from . import enums


class NotificationChannelConfig(TimeStampedUUIDModel):
    channel = models.CharField(max_length=10, choices=enums.Channel.choices, unique=True)
    provider = models.CharField(max_length=40, blank=True)      # Hubtel/Resend/Meta/Firebase
    cost = models.DecimalField(max_digits=8, decimal_places=4, default=0)  # per SMS segment / msg
    is_active = models.BooleanField(default=True)
    mode = models.CharField(max_length=16, default="all",
                            choices=[("all", "All messages"), ("receipts_only", "Receipts only")])
    use_for = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return f"{self.channel}:{self.provider}"


class MessageTemplate(TimeStampedUUIDModel):
    key = models.CharField(max_length=60, unique=True)          # == outbox topic
    name = models.CharField(max_length=120)
    trigger_event = models.CharField(max_length=60, blank=True)
    channels = models.JSONField(default=list)                   # e.g. ["push","sms"]
    state = models.CharField(max_length=10, choices=enums.TemplateState.choices,
                             default=enums.TemplateState.DRAFT, db_index=True)

    def __str__(self):
        return self.key


class MessageTemplateTranslation(TimeStampedUUIDModel):
    template = models.ForeignKey(MessageTemplate, on_delete=models.CASCADE,
                                 related_name="translations")
    language = models.CharField(max_length=8, default="en")
    # "" = the default body for every channel; "sms"/"push"/"whatsapp"/"email"
    # overrides it for that channel.
    channel = models.CharField(max_length=10, blank=True, default="")
    subject = models.CharField(max_length=160, blank=True)      # email subject
    body = models.TextField()

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [models.UniqueConstraint(fields=["template", "language", "channel"],
                                               name="uniq_template_language_channel")]

    def __str__(self):
        return f"{self.template.key}:{self.language}"


class Notification(TimeStampedUUIDModel):
    recipient = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                  related_name="notifications")
    template = models.ForeignKey(MessageTemplate, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    channel = models.CharField(max_length=10, choices=enums.Channel.choices)
    subject = models.CharField(max_length=160, blank=True)
    body = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=enums.NotificationStatus.choices,
                              default=enums.NotificationStatus.QUEUED, db_index=True)
    cost = models.DecimalField(max_digits=8, decimal_places=4, default=0)
    segments = models.PositiveSmallIntegerField(default=0)
    provider_message_id = models.CharField(max_length=80, blank=True)
    error = models.CharField(max_length=255, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Queued rows are held until this time (scheduled nudges); null = send asap.
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)       # buyer bell
    dedupe_key = models.CharField(max_length=120, unique=True)
    # loose references for the CRM/admin views
    related_order_id = models.UUIDField(null=True, blank=True)
    related_campaign_id = models.UUIDField(null=True, blank=True)
    related_refund_id = models.UUIDField(null=True, blank=True)

    def __str__(self):
        return f"{self.channel}:{self.recipient_id}:{self.status}"



class StaffAlert(models.Model):
    """In-app alert for one staff member (the bell). Fan-out on write; title and
    body are snapshotted at creation. Unread repeats collapse on dedupe_key."""

    TONES = [("good", "good"), ("warn", "warn"), ("bad", "bad"), ("info", "info"),
             ("neutral", "neutral")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name="alerts")
    kind = models.CharField(max_length=40)
    area = models.CharField(max_length=30, blank=True)       # re-checked at read time
    tone = models.CharField(max_length=8, choices=TONES, default="info")
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=240, blank=True)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.UUIDField(null=True, blank=True)
    target_ref = models.CharField(max_length=64, blank=True)
    dedupe_key = models.CharField(max_length=120, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(fields=["recipient", "read_at", "created_at"],
                         name="staffalert_inbox_idx"),
            models.Index(fields=["recipient", "dedupe_key"], name="staffalert_dedupe_idx"),
        ]

    def __str__(self):
        return f"{self.kind}:{self.title}"



class FeedItem(models.Model):
    """One buyer-facing update per event (the in-app notifications list),
    whatever channels it was also sent on. Kept 90 days."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="feed")
    kind = models.CharField(max_length=24)
    category = models.CharField(max_length=10)                   # orders | campaigns | refunds | account
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True)
    link_type = models.CharField(max_length=10, blank=True)      # order | campaign | refund
    link_id = models.UUIDField(null=True, blank=True)
    dedupe_key = models.CharField(max_length=160, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [models.Index(fields=["customer", "read_at", "created_at"],
                                name="feed_inbox_idx")]


class EmailSuppression(models.Model):
    """Addresses we stop emailing: a permanent bounce or a spam complaint (from Resend's webhook)."""
    REASONS = [("bounced", "Bounced"), ("complained", "Marked as spam"), ("suppressed", "Suppressed by Resend")]
    email = models.EmailField(unique=True)
    reason = models.CharField(max_length=12, choices=REASONS)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.email} ({self.reason})"
