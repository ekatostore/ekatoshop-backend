"""
Replace em dashes (—) with hyphens in stored text people see: message templates
(sent by SMS/email — a dash also forces costlier Unicode SMS), the buyer's
updates feed, the Ops bell, saved settings, role descriptions and ledger
account names.

Not touched, on purpose: Notification (the record of what was actually sent)
and AuditLog (append-only, write-protected by a database trigger).

The rules are copied here rather than imported: a migration must behave the
same forever, whatever later happens to app code. Reverse is a no-op.
"""
import re

from django.db import migrations

EM = "\u2014"
RULES = [
    (re.compile(r"([\"'])\u2014([\"'])"), r"\1-\2"),               # "—" as a quoted value
    (re.compile(r" \u2014([\"'])"), r" -\1"),                        # "₵ —"
    (re.compile(r"([\"'])\u2014 "), r"\1- "),                        # "— note"
    (re.compile(r"^([ \t]*)\u2014[ \t]*$", re.M), r"\1-"),           # a value / line that is only a dash
    (re.compile(r"^([ \t]*)\u2014 ?", re.M), r"\1- "),                # starts with a dash
    (re.compile(r" ?\u2014$", re.M), " -"),                            # ends with a dash
    (re.compile(r" ?\u2014 ?"), " - "),                                # in a sentence
]


def convert(text):
    if not isinstance(text, str) or EM not in text:
        return text
    for pattern, repl in RULES:
        text = pattern.sub(repl, text)
    return text


def convert_json(value):
    if isinstance(value, str):
        return convert(value)
    if isinstance(value, list):
        return [convert_json(v) for v in value]
    if isinstance(value, dict):
        return {k: convert_json(v) for k, v in value.items()}
    return value


TEXT_FIELDS = [
    ("notifications", "MessageTemplate", ["name"]),
    ("notifications", "MessageTemplateTranslation", ["subject", "body"]),
    ("notifications", "FeedItem", ["title", "body"]),
    ("notifications", "StaffAlert", ["title", "body"]),
    ("accounts", "Role", ["name", "description"]),
    ("ledger", "LedgerAccount", ["name"]),
]


def forwards(apps, schema_editor):
    from django.db.models import Q

    for app_label, model_name, fields in TEXT_FIELDS:
        Model = apps.get_model(app_label, model_name)
        has_dash = Q()
        for f in fields:
            has_dash |= Q(**{f"{f}__contains": EM})
        for obj in Model.objects.filter(has_dash).iterator():
            for f in fields:
                setattr(obj, f, convert(getattr(obj, f)))
            obj.save(update_fields=fields)

    Setting = apps.get_model("platform", "Setting")
    for s in Setting.objects.all().iterator():
        new = convert_json(s.payload)
        if new != s.payload:
            s.payload = new
            s.save(update_fields=["payload"])


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0013_email_delivery"),
        ("accounts", "0013_avatar_url"),
        ("ledger", "0004_seed_operating_freight_duty"),
        ("platform", "0008_rebrand_company_name"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
