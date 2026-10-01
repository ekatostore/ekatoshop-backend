# Hand-written for the settings v2 change (2026-09-27).
from django.db import migrations

TEMPLATES = {
    "campaign.cancelled": ("Campaign cancelled", ["sms", "push"],
                           "{campaign_title} has been cancelled. Your refund is on its way."),
    "campaign.t_minus_24h": ("Campaign closes in 24 hours", ["push"],
                             "24 hours left: {campaign_title} closes tomorrow. Share it to help "
                             "it reach its target."),
}


def seed(apps, schema_editor):
    Template = apps.get_model("notifications", "MessageTemplate")
    Translation = apps.get_model("notifications", "MessageTemplateTranslation")
    for key, (name, channels, body) in TEMPLATES.items():
        t, created = Template.objects.get_or_create(
            key=key, defaults={"name": name, "trigger_event": key, "channels": channels,
                               "state": "active"})
        if created:
            Translation.objects.get_or_create(template=t, language="en", channel="",
                                              defaults={"subject": "", "body": body})


def unseed(apps, schema_editor):
    apps.get_model("notifications", "MessageTemplate").objects.filter(
        key__in=list(TEMPLATES)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0007_channelconfig_mode'),
    ]

    operations = [migrations.RunPython(seed, unseed)]
