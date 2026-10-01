from django.contrib import admin

from .models import Refund, RefundBatch, Transfer


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = ("code", "order", "amount", "status", "attempts", "escalated", "sla_due_at")
    list_filter = ("status", "escalated", "resolution")
    search_fields = ("code",)


@admin.register(Transfer)
class TransferAdmin(admin.ModelAdmin):
    list_display = ("purpose", "amount", "destination", "status", "reference", "completed_at")
    list_filter = ("purpose", "status")
    search_fields = ("reference", "paystack_transfer_code")


admin.site.register(RefundBatch)


from .models import (  # noqa: E402
    FeePosting,
    ReconciliationLine,
    ReconciliationRun,
    Settlement,
)


class ReconLineInline(admin.TabularInline):
    model = ReconciliationLine
    extra = 0
    can_delete = False


@admin.register(ReconciliationRun)
class ReconRunAdmin(admin.ModelAdmin):
    list_display = ("provider", "statement_date", "statement_lines", "matched", "run_by")
    inlines = [ReconLineInline]


@admin.register(Settlement)
class SettlementAdmin(admin.ModelAdmin):
    list_display = ("paystack_settlement_id", "amount", "fees_deducted", "settled_at")


admin.site.register(FeePosting)
