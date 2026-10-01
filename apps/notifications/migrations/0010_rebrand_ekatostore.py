# Hand-written for the ekatoshop -> ekatostore rename (2026-09-27).
"""Rebrand message templates already in the database (the seed migrations were
edited too, but those only affect fresh installs). Case is preserved:
ekatoshop -> ekatostore, Ekatoshop -> Ekatostore, EKATOSHOP -> EKATOSTORE."""
from django.db import migrations

PAIRS = (("EKATOSHOP", "EKATOSTORE"), ("Ekatoshop", "Ekatostore"), ("ekatoshop", "ekatostore"))


def _swap(text):
    for old, new in PAIRS:
        text = text.replace(old, new)
    return text


def forwards(apps, schema_editor):
    Template = apps.get_model("notifications", "MessageTemplate")
    Translation = apps.get_model("notifications", "MessageTemplateTranslation")
    for t in Template.objects.filter(name__icontains="ekatoshop"):
        t.name = _swap(t.name)
        t.save(update_fields=["name"])
    for tr in Translation.objects.all():
        subject, body = _swap(tr.subject or ""), _swap(tr.body or "")
        if subject != (tr.subject or "") or body != (tr.body or ""):
            tr.subject, tr.body = subject, body
            tr.save(update_fields=["subject", "body"])


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0009_staffalert'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
