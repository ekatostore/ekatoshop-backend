from django.contrib import admin

from .models import AuditLog, Setting


@admin.register(Setting)
class SettingAdmin(admin.ModelAdmin):
    list_display = ("group", "last_edited_by", "updated_at")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("occurred_at", "action", "actor", "target_type", "target_ref")
    list_filter = ("action", "target_type")
    search_fields = ("target_ref", "action")
    readonly_fields = ("occurred_at", "actor", "action", "target_type", "target_id",
                       "target_ref", "metadata")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


from .models import ExportJob, ImportJob  # noqa: E402


@admin.register(ImportJob)
class ImportJobAdmin(admin.ModelAdmin):
    list_display = ("type", "filename", "status", "created", "updated", "created_by")


@admin.register(ExportJob)
class ExportJobAdmin(admin.ModelAdmin):
    list_display = ("type", "row_count", "includes_pii", "created_by", "created_at")
    list_filter = ("type", "includes_pii")


from .models import ReportSchedule  # noqa: E402


@admin.register(ReportSchedule)
class ReportScheduleAdmin(admin.ModelAdmin):
    list_display = ("report", "frequency", "time", "timezone", "created_by", "next_run_at",
                    "is_active")
    list_filter = ("frequency", "is_active")
