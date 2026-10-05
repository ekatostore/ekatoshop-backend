from django.apps import AppConfig


class EngagementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.engagement"
    label = "engagement"

    def ready(self):
        from django.db.models.signals import pre_delete

        from .requests import release_requests_of

        def _release(sender, instance, **kwargs):
            release_requests_of(instance)

        pre_delete.connect(_release, sender=self.apps.get_model("campaigns", "Campaign"),
                           dispatch_uid="engagement.release_requests_of_deleted_campaign", weak=False)
