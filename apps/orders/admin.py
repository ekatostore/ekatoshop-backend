from django.contrib import admin

from .models import Order, OrderEvent, OrderItem, Payment, PaystackWebhookEvent


class OrderEventInline(admin.TabularInline):
    model = OrderEvent
    extra = 0
    readonly_fields = ("type", "description", "actor", "created_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    readonly_fields = ("channel", "amount", "status", "paystack_reference", "is_manual",
                       "paid_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("code", "customer", "campaign", "quantity", "total_amount",
                    "status", "escrow_state", "is_held")
    list_filter = ("status", "escrow_state", "is_held")
    search_fields = ("code",)
    readonly_fields = ("code", "escrow_state", "total_amount")
    inlines = [PaymentInline, OrderEventInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("order", "channel", "amount", "status", "is_manual", "paid_at")
    list_filter = ("status", "channel", "is_manual")
    search_fields = ("paystack_reference",)


@admin.register(PaystackWebhookEvent)
class WebhookAdmin(admin.ModelAdmin):
    list_display = ("event_type", "paystack_event_id", "signature_valid", "processed_at")
    list_filter = ("event_type", "signature_valid")


admin.site.register(OrderItem)
