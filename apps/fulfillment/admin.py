from django.contrib import admin

from .models import PurchaseOrder, PurchaseOrderLine, SupplierPayment


class POLineInline(admin.TabularInline):
    model = PurchaseOrderLine
    extra = 0


class SupplierPaymentInline(admin.TabularInline):
    model = SupplierPayment
    extra = 0
    readonly_fields = ("kind", "amount", "bank_ref", "confirmed_by", "paid_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ("code", "supplier", "campaign", "stage", "units", "total_ghs", "eta")
    list_filter = ("stage",)
    search_fields = ("code",)
    inlines = [POLineInline, SupplierPaymentInline]


from .models import LastMileBooking, Shipment, ShipmentEvent, ShipmentLine  # noqa: E402


class ShipmentLineInline(admin.TabularInline):
    model = ShipmentLine
    extra = 0


class ShipmentEventInline(admin.TabularInline):
    model = ShipmentEvent
    extra = 0
    readonly_fields = ("from_stage", "to_stage", "stage_date", "affected_order_count",
                       "notified_count", "actor")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ("code", "mode", "current_stage", "units", "order_count",
                    "exception_flag", "eta")
    list_filter = ("mode", "current_stage", "exception_flag")
    search_fields = ("code",)
    inlines = [ShipmentLineInline, ShipmentEventInline]


admin.site.register(LastMileBooking)


from .models import Courier  # noqa: E402


@admin.register(Courier)
class CourierAdmin(admin.ModelAdmin):
    list_display = ("name", "contracted", "phone", "is_active")
    list_filter = ("contracted", "is_active")
    search_fields = ("name", "phone")
