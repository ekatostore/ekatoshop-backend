# Hand-written for the console-gaps change (2026-09-27).
"""Seed the templates the ops console's notify_* flags use. get_or_create only:
a template already edited in the admin is left untouched. Placeholders are
filled from the context each call site passes (see apps/notifications/api.py)."""
from django.db import migrations

# key: (name, channels, english body)
TEMPLATES = {
    "on_hold": (
        "Order on hold", ["sms", "push"],
        "Your order {order_code} is on hold: {reason}. We'll update you shortly."),
    "deadline_extended": (
        "Campaign deadline extended", ["push", "sms"],
        "{campaign_title} now closes on {deadline}. Your order stays reserved."),
    "moq_reached_v2": (
        "Campaign target reached (v2)", ["sms", "push"],
        "Great news! {campaign_title} hit its target. Your order is confirmed and "
        "we're placing it with the supplier now."),
    "delivery_today": (
        "Out for delivery today", ["sms", "push"],
        "Your ekatostore order {order_code} is out for delivery today with {courier}"
        "{window_text}."),
    "quantity_changed": (
        "Order quantity changed", ["sms", "push"],
        "Order {order_code} is now {quantity} unit(s). {next_step}"),
    "order_cancelled_staff": (
        "Order cancelled by ekatostore", ["sms", "push"],
        "Your order {order_code} has been cancelled. Refund {refund_code} of GHS "
        "{amount} {refund_destination}."),
}


def seed(apps, schema_editor):
    Template = apps.get_model("notifications", "MessageTemplate")
    Translation = apps.get_model("notifications", "MessageTemplateTranslation")
    for key, (name, channels, body) in TEMPLATES.items():
        tmpl, created = Template.objects.get_or_create(
            key=key, defaults={"name": name, "trigger_event": key,
                               "channels": channels, "state": "active"})
        if created:
            Translation.objects.get_or_create(
                template=tmpl, language="en", defaults={"subject": "", "body": body})


def unseed(apps, schema_editor):
    apps.get_model("notifications", "MessageTemplate").objects.filter(
        key__in=list(TEMPLATES)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0003_notification_scheduled_for'),
    ]

    operations = [migrations.RunPython(seed, unseed)]
