from django.db import models


class Channel(models.TextChoices):
    SMS = "sms", "SMS"
    PUSH = "push", "Push"
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"


class TemplateState(models.TextChoices):
    ACTIVE = "active", "Active"
    DRAFT = "draft", "Draft"


class NotificationStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENT = "sent", "Sent"
    DELIVERED = "delivered", "Delivered"          # email: from Resend's webhook
    BOUNCED = "bounced", "Bounced"
    COMPLAINED = "complained", "Marked as spam"
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Skipped"
