from django.apps import AppConfig


class CommonConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common"
    label = "common"

    def ready(self):
        # Every ModelSerializer: model DecimalFields accept "24,999", "¥ 24,999.00", "15%".
        from django.db import models
        from rest_framework import serializers

        from .drf_fields import LenientDecimalField

        serializers.ModelSerializer.serializer_field_mapping[models.DecimalField] = LenientDecimalField
