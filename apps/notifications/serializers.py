from rest_framework import serializers

from apps.notifications.enums import Channel as CommsChannel   # labelled: matches CommsChannelEnum in the API docs
from .models import (
    MessageTemplate,
    MessageTemplateTranslation,
    Notification,
    NotificationChannelConfig,
)


class NotificationChannelConfigSerializer(serializers.ModelSerializer):
    connected = serializers.SerializerMethodField(
        help_text="A real provider is set up for this channel (only connected channels can be switched on).")

    class Meta:
        model = NotificationChannelConfig
        fields = ["id", "channel", "provider", "cost", "is_active", "mode", "use_for", "connected"]

    def get_connected(self, obj) -> bool:
        from . import providers
        return providers.is_connected(obj.channel)

    def validate(self, attrs):
        from . import providers
        channel = attrs.get("channel") or getattr(self.instance, "channel", None)
        # Only switching ON is refused (or creating it on); editing other fields and
        # switching off always work.
        if self.instance is not None:
            switching_on = attrs.get("is_active") is True and not self.instance.is_active
        else:
            switching_on = attrs.get("is_active", True)
        if switching_on and channel and not providers.is_connected(channel) and not providers.stubs_allowed():
            label = providers.CHANNEL_LABEL.get(channel, channel)
            raise serializers.ValidationError({"is_active": [
                f"{label} has no provider set up yet, so it can't be switched on - its messages would never be delivered."]})
        return attrs


class TemplateTranslationSerializer(serializers.ModelSerializer):
    class Meta:
        model = MessageTemplateTranslation
        fields = ["id", "template", "language", "channel", "subject", "body"]
        extra_kwargs = {"channel": {"help_text": '"" = default for every channel; or '
                                                 'sms / push / whatsapp / email'}}

    def validate_channel(self, value):
        if value not in ("", "sms", "push", "whatsapp", "email"):
            raise serializers.ValidationError("Use '', sms, push, whatsapp or email.")
        return value


class MessageTemplateSerializer(serializers.ModelSerializer):
    translations = TemplateTranslationSerializer(many=True, read_only=True)
    sent_30d = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = MessageTemplate
        fields = ["id", "key", "name", "trigger_event", "channels", "state",
                  "sent_30d", "translations", "created_at"]


class TemplateTestSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=["sms", "whatsapp", "email"])
    body = serializers.CharField(required=False, allow_blank=True, allow_null=True,
                                 default=None, help_text="Unsaved draft; omit = saved body.")
    subject = serializers.CharField(required=False, allow_blank=True, allow_null=True,
                                    default=None)
    language = serializers.CharField(required=False, default="en", max_length=8)


class TemplatePreviewSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=CommsChannel.choices)
    language = serializers.CharField(required=False, default="en", max_length=8)
    body = serializers.CharField(required=False, allow_blank=True, allow_null=True,
                                 default=None)
    subject = serializers.CharField(required=False, allow_blank=True, allow_null=True,
                                    default=None)
    order_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    customer_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "recipient", "template", "channel", "subject", "body",
                  "status", "cost", "segments", "sent_at", "created_at"]


class CustomerNotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "channel", "subject", "body", "status", "sent_at", "read_at",
                  "created_at"]
