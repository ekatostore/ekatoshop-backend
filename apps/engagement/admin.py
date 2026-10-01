from django.contrib import admin

from .models import ProductRequest, Referral, RestockSubscription, SavedCampaign


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("referrer", "referred", "credit_amount", "status", "granted_at")
    list_filter = ("status",)


@admin.register(ProductRequest)
class ProductRequestAdmin(admin.ModelAdmin):
    list_display = ("product_text", "customer", "willing_price", "quantity", "status")
    list_filter = ("status",)
    search_fields = ("product_text",)


admin.site.register(SavedCampaign)
admin.site.register(RestockSubscription)
