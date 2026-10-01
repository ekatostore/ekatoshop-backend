from django.db import models


class CampaignStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    LIVE = "live", "Live"
    CLOSING = "closing", "Closing soon"
    TARGET_MET = "target_met", "Target met"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"
