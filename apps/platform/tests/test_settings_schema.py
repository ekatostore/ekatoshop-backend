"""Typed settings-schema surface for the structured settings editor."""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser

pytestmark = pytest.mark.django_db


def test_settings_schema_is_typed_with_values():
    staff = StaffUser.objects.create_user(email="o@e.test", full_name="O",
                                          password="pw-xxxxxxxxxx",
                                          role=Role.objects.get(name="Owner"))
    api = APIClient()
    api.force_authenticate(user=staff)
    r = api.get("/api/v1/platform/settings/schema/")
    assert r.status_code == 200
    groups = {g["group"] for g in r.data}
    assert {"campaign", "money", "tax"} <= groups
    money = next(g for g in r.data if g["group"] == "money")
    fx = next(f for f in money["fields"] if f["key"] == "fx_buffer_pct")
    assert fx["type"] == "number" and fx["unit"] == "%"
    assert "value" in fx and "default" in fx           # render-ready
    cur = next(f for f in money["fields"] if f["key"] == "display_currency")
    assert cur["type"] == "choice" and cur["choices"] == ["GHS"]


def test_ledger_line_date_range_filter_accepted():
    staff = StaffUser.objects.create_user(email="f@e.test", full_name="F",
                                          password="pw-xxxxxxxxxx",
                                          role=Role.objects.get(name="Owner"))
    api = APIClient()
    api.force_authenticate(user=staff)
    r = api.get("/api/v1/ledger/lines/"
                "?posted_from=2020-01-01T00:00:00Z&posted_to=2020-12-31T00:00:00Z")
    assert r.status_code == 200          # filter recognised, not 400
