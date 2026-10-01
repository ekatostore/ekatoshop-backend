# Hand-written for the finance/ops gaps change (2026-09-27).
"""One buyer message per shipment stage (shipment.stage.<stage>). The engine
uses these for shipment.stage_change and falls back to the generic template.
get_or_create only: templates already edited in the admin are left alone."""
from django.db import migrations

STAGES = {
    "dispatched": ("Shipment dispatched", "Your order has left the supplier ({shipment_code}). Next stop: the port."),
    "in_transit": ("Shipment in transit", "Your order is on its way to Ghana ({shipment_code}){eta_text}."),
    "customs": ("Shipment at customs", "Your order has arrived and is clearing customs ({shipment_code})."),
    "warehouse": ("Shipment at warehouse", "Your order is at our {warehouse} warehouse. We'll book delivery shortly."),
    "out_for_delivery": ("Out for delivery", "Your order is out for delivery today ({shipment_code})."),
    "delivered": ("Delivered", "Your order has been delivered. Thanks for buying with ekatostore!"),
}


def seed(apps, schema_editor):
    Template = apps.get_model("notifications", "MessageTemplate")
    Translation = apps.get_model("notifications", "MessageTemplateTranslation")
    for stage, (name, body) in STAGES.items():
        key = f"shipment.stage.{stage}"
        tmpl, created = Template.objects.get_or_create(
            key=key, defaults={"name": name, "trigger_event": "shipment.stage_change",
                               "channels": ["push", "sms"], "state": "active"})
        if created:
            Translation.objects.get_or_create(template=tmpl, language="en",
                                              defaults={"subject": "", "body": body})


def unseed(apps, schema_editor):
    apps.get_model("notifications", "MessageTemplate").objects.filter(
        key__in=[f"shipment.stage.{s}" for s in STAGES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0004_seed_console_templates'),
    ]

    operations = [migrations.RunPython(seed, unseed)]
