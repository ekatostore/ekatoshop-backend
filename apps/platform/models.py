"""
Platform: settings store + immutable audit log (Phase 10a).

Setting holds one editable JSON payload per group; services read via
get_setting() which layers the DB payload over code defaults. AuditLog is an
append-only trail (DB-trigger enforced) of every money / campaign / settings
action, with the acting staff member (null = System).
"""
import uuid

from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedUUIDModel

from . import enums


class Setting(TimeStampedUUIDModel):
    group = models.CharField(max_length=20, choices=enums.SettingGroup.choices, unique=True)
    payload = models.JSONField(default=dict)
    last_edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="+")

    def __str__(self):
        return f"settings:{self.group}"


class AuditLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                              null=True, blank=True, related_name="+",
                              help_text="Null = System.")
    actor_name = models.CharField(max_length=120, blank=True)   # snapshot at write time
    action = models.CharField(max_length=120)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.UUIDField(null=True, blank=True)
    target_ref = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ("-occurred_at",)

    def __str__(self):
        return f"{self.action}:{self.target_ref}"

    # Append-only: the DB trigger (platform 0002) is the real guard; these stop
    # the ORM from even trying.
    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Audit log rows are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Audit log rows are immutable.")


class ImportJob(TimeStampedUUIDModel):
    type = models.CharField(max_length=20, choices=enums.ImportType.choices)
    filename = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=enums.JobStatus.choices,
                              default=enums.JobStatus.PENDING)
    rows = models.PositiveIntegerField(default=0)
    created = models.PositiveIntegerField(default=0)
    updated = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")

    def __str__(self):
        return f"import:{self.type}:{self.status}"


class ExportJob(TimeStampedUUIDModel):
    type = models.CharField(max_length=20, choices=enums.ExportType.choices)
    status = models.CharField(max_length=10, choices=enums.JobStatus.choices,
                              default=enums.JobStatus.DONE)
    row_count = models.PositiveIntegerField(default=0)
    includes_pii = models.BooleanField(default=False)
    filters = models.JSONField(default=dict, blank=True)
    format = models.CharField(max_length=8, default="csv")
    columns = models.JSONField(default=list, blank=True)
    download_url = models.URLField(max_length=500, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")

    def __str__(self):
        return f"export:{self.type}:{self.row_count}"


class ReportSchedule(TimeStampedUUIDModel):
    """A staff member's standing request to have a report emailed on a cadence
    (Schedule this report). Delivery is handled by a beat task; see services."""

    report = models.SlugField(max_length=60)
    frequency = models.CharField(max_length=10, choices=enums.ReportFrequency.choices)
    weekday = models.CharField(max_length=10, choices=enums.Weekday.choices, blank=True)
    day_of_month = models.PositiveSmallIntegerField(null=True, blank=True)   # 1-28
    time = models.TimeField()
    timezone = models.CharField(max_length=40, default="GMT")
    recipients = models.JSONField(default=list)       # list of emails
    attachments = models.JSONField(default=list)      # subset of ["pdf", "csv"]
    is_active = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                   related_name="report_schedules")

    def __str__(self):
        return f"{self.report}:{self.frequency}"
