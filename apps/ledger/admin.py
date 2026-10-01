from django.contrib import admin

from .models import JournalEntry, JournalLine, LedgerAccount


@admin.register(LedgerAccount)
class LedgerAccountAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "type", "normal_balance", "is_control", "is_active")
    list_filter = ("type", "is_control", "is_active")
    search_fields = ("code", "name")


class JournalLineInline(admin.TabularInline):
    model = JournalLine
    extra = 0
    can_delete = False
    readonly_fields = ("account", "debit_amount", "credit_amount", "currency",
                       "customer_id", "order_id", "po_id", "refund_id", "supplier_id")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    list_display = ("entry_no", "posted_at", "source_type", "actor", "description")
    list_filter = ("source_type",)
    search_fields = ("description", "entry_no")
    inlines = [JournalLineInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False       # append-only

    def has_delete_permission(self, request, obj=None):
        return False
