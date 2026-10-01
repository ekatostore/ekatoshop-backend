"""No em dashes ( - ) in backend text people see: code, and text already stored."""
import importlib
import pathlib

import pytest
from django.apps import apps as django_apps

from apps.accounts.models import Role
from apps.ledger.models import LedgerAccount
from apps.notifications.models import FeedItem, MessageTemplateTranslation, Notification, StaffAlert
from apps.platform.models import Setting

EM = "\u2014"   # written as an escape so this file passes its own guard
APPS = pathlib.Path(__file__).resolve().parents[2]


def test_no_em_dash_in_backend_code():
    """Migrations are history and keep theirs; everything else uses a hyphen."""
    offenders = [
        f"{p.relative_to(APPS.parent)}:{i}"
        for p in sorted(APPS.rglob("*.py")) if "migrations" not in p.parts
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if EM in line
    ]
    assert not offenders, "Use a hyphen (-) instead of an em dash: " + ", ".join(offenders[:10])


@pytest.mark.django_db
def test_seeded_text_is_converted_by_the_migration():
    assert not MessageTemplateTranslation.objects.filter(body__contains=EM).exists()
    assert not MessageTemplateTranslation.objects.filter(subject__contains=EM).exists()
    assert Role.objects.get(name="Warehouse").description.startswith("Shipment stages only - no money")
    assert LedgerAccount.objects.get(code="1000").name == "Cash - Paystack balance"


@pytest.mark.django_db
def test_migration_converts_stored_text_but_not_what_was_sent(customer_factory, owner):
    mig = importlib.import_module("apps.notifications.migrations.0014_replace_em_dashes")
    cust = customer_factory("0245680001")
    feed = FeedItem.objects.create(customer=cust, kind="shipment_update", category="orders",
                                   title=f"Left Tema {EM} on its way", body=f"ETA{EM}Friday", dedupe_key="dash-1")
    alert = StaffAlert.objects.create(recipient=owner, kind="moq_reached",
                                      title=f"#2041 reached MOQ {EM} 102/100", body=EM)
    Setting.objects.update_or_create(group="dash_test", defaults={"payload": {"note": f"a {EM} b", "list": [EM], "n": 3}})
    sent = Notification.objects.create(recipient=cust, channel="sms", subject="", body=f"Great news {EM} you joined",
                                       status="sent", dedupe_key="dash-3")

    mig.forwards(django_apps, None)

    feed.refresh_from_db()
    alert.refresh_from_db()
    sent.refresh_from_db()
    assert feed.title == "Left Tema - on its way" and feed.body == "ETA - Friday"
    assert alert.title == "#2041 reached MOQ - 102/100" and alert.body == "-"
    assert Setting.objects.get(group="dash_test").payload == {"note": "a - b", "list": ["-"], "n": 3}
    assert sent.body == f"Great news {EM} you joined"   # the record of what was actually sent stays as sent


def test_conversion_rules():
    mig = importlib.import_module("apps.notifications.migrations.0014_replace_em_dashes")
    assert mig.convert(f"a {EM} b") == "a - b"
    assert mig.convert(f"a{EM}b") == "a - b"
    assert mig.convert(EM) == "-"                       # a stored value that's only a dash
    assert mig.convert(f"{EM} note") == "- note"         # no leading space
    assert mig.convert(f"total {EM}") == "total -"       # no trailing space
    assert mig.convert(f'"{EM}"') == '"-"'
    assert mig.convert_json({"v": EM, "l": [f"x{EM}y"], "n": 1}) == {"v": "-", "l": ["x - y"], "n": 1}
