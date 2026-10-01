from django.contrib import admin

from .models import (
    MessageTemplate,
    MessageTemplateTranslation,
    Notification,
    NotificationChannelConfig,
)


class TranslationInline(admin.TabularInline):
    model = MessageTemplateTranslation
    extra = 0


@admin.register(MessageTemplate)
class MessageTemplateAdmin(admin.ModelAdmin):
    list_display = ("key", "name", "state")
    list_filter = ("state",)
    inlines = [TranslationInline]


@admin.register(NotificationChannelConfig)
class ChannelConfigAdmin(admin.ModelAdmin):
    list_display = ("channel", "provider", "cost", "is_active")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("channel", "recipient", "status", "cost", "sent_at")
    list_filter = ("channel", "status")
