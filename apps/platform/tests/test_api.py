import pytest

pytestmark = pytest.mark.django_db

SETTINGS = "/api/v1/platform/settings/"
AUDIT = "/api/v1/platform/audit/"
FIN = "/api/v1/platform/analytics/financial/"
FUNNEL = "/api/v1/platform/analytics/campaigns/"
OPS = "/api/v1/platform/analytics/operations/"


def test_settings_rbac(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get(SETTINGS).status_code == 403          # settings_admin only
    api.force_authenticate(user=staff_factory("owner@e.test", "Owner"))
    r = api.get(SETTINGS)
    assert r.status_code == 200 and "campaign" in r.data


def test_settings_update_and_audit(api, staff_factory):
    api.force_authenticate(user=staff_factory("owner2@e.test", "Owner"))
    r = api.put("/api/v1/platform/settings/refund/", {"payload": {"sla_working_days": 7}},
                format="json")
    assert r.status_code == 200 and r.data["payload"]["sla_working_days"] == 7
    assert api.get(AUDIT).data["count"] >= 1


def test_analytics_rbac(api, staff_factory):
    # financial -> ledger_finance
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.get(FIN).status_code == 200
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    assert api.get(FIN).status_code == 403
    # funnel -> campaigns (Ops ok)
    assert api.get(FUNNEL).status_code == 200
    # operations -> orders_customers (Support ok, Warehouse no)
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get(OPS).status_code == 200
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get(OPS).status_code == 403
