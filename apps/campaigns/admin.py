from django.contrib import admin

from .models import Campaign, CampaignImage, CampaignTier, FxRate


class CampaignTierInline(admin.TabularInline):
    model = CampaignTier
    extra = 0


class CampaignImageInline(admin.TabularInline):
    model = CampaignImage
    extra = 0


@admin.register(FxRate)
class FxRateAdmin(admin.ModelAdmin):
    list_display = ("date", "source", "cny_to_ghs", "buffer_pct")


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "status", "moq_target", "committed_units",
                    "deadline", "tiers_locked")
    list_filter = ("status", "category")
    search_fields = ("code", "title")
    readonly_fields = ("committed_units", "tiers_locked", "published_at",
                       "landed_cost_ghs", "fx_rate")
    inlines = [CampaignTierInline, CampaignImageInline]
