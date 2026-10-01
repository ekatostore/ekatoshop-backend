"""Seed channel configs + message templates and translations. Idempotent.

Twi (tw) bodies are best-effort placeholders and should be reviewed by a native
speaker; the engine falls back to English when a translation is absent.
"""
from django.db import migrations

CHANNELS = [
    ("push", "Firebase", "0.0000"),
    ("sms", "Hubtel", "0.0900"),
    ("whatsapp", "Meta", "0.0000"),
    ("email", "Resend", "0.0000"),
]

# key: (name, channels, {lang: (subject, body)})
TEMPLATES = {
    "campaign.moq_reached": (
        "Campaign target reached", ["push", "sms"],
        {"en": ("", "Great news! {campaign_title} reached its target — your order is "
                    "confirmed and we're placing the bulk order."),
         "tw": ("", "Asɛmpa! {campaign_title} adu ne botae so — wo order no aba mu.")}),
    "campaign.failed": (
        "Campaign failed", ["push", "sms"],
        {"en": ("", "{campaign_code} didn't reach its target. Your refund is on the "
                    "way within 5 working days.")}),
    "shipment.created": (
        "Order shipped", ["push"],
        {"en": ("", "Your order has shipped ({shipment_code}). We'll keep you posted.")}),
    "shipment.stage_change": (
        "Shipment update", ["push"],
        {"en": ("", "Update: your shipment {shipment_code} is now {stage}.")}),
    "shipment.exception": (
        "Shipment delay", ["push", "sms"],
        {"en": ("", "Heads up: shipment {shipment_code} has a delay. We're on it.")}),
    "refund.queued": (
        "Refund queued", ["sms", "push"],
        {"en": ("", "Refund {refund_code} of GHS {amount} is on the way (within 5 "
                    "working days).")}),
    "refund.completed": (
        "Refund sent", ["sms", "push"],
        {"en": ("", "Refund {refund_code} of GHS {amount} has been sent to your "
                    "Mobile Money."),
         "tw": ("", "Wo sika {amount} (GHS) a wɔsan de ma wo ({refund_code}) akɔ wo "
                    "MoMo so.")}),
    "refund.failed": (
        "Refund issue", ["sms"],
        {"en": ("", "We couldn't process refund {refund_code}. We'll reach out to "
                    "sort it out.")}),
    "refund.store_credit": (
        "Wallet credited", ["sms", "push"],
        {"en": ("", "GHS {amount} has been added to your ekatostore wallet.")}),
}


def seed(apps, schema_editor):
    Config = apps.get_model("notifications", "NotificationChannelConfig")
    Template = apps.get_model("notifications", "MessageTemplate")
    Translation = apps.get_model("notifications", "MessageTemplateTranslation")
    for channel, provider, cost in CHANNELS:
        Config.objects.update_or_create(
            channel=channel,
            defaults={"provider": provider, "cost": cost, "is_active": True})
    for key, (name, channels, langs) in TEMPLATES.items():
        tmpl, _ = Template.objects.update_or_create(
            key=key, defaults={"name": name, "trigger_event": key,
                               "channels": channels, "state": "active"})
        for lang, (subject, body) in langs.items():
            Translation.objects.update_or_create(
                template=tmpl, language=lang,
                defaults={"subject": subject, "body": body})


def unseed(apps, schema_editor):
    apps.get_model("notifications", "MessageTemplate").objects.filter(
        key__in=list(TEMPLATES)).delete()
    apps.get_model("notifications", "NotificationChannelConfig").objects.filter(
        channel__in=[c[0] for c in CHANNELS]).delete()


class Migration(migrations.Migration):
    dependencies = [("notifications", "0001_initial")]
    operations = [migrations.RunPython(seed, unseed)]
