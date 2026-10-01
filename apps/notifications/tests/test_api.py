import pytest

from apps.finance import services as fin
from apps.notifications.engine import drain_outbox
from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db

TEMPLATES = "/api/v1/notifications/templates/"
CHANNELS = "/api/v1/notifications/channel-configs/"
LOG = "/api/v1/notifications/log/"
DRAIN = "/api/v1/notifications/drain/"


def test_template_management_rbac(api, staff_factory):
    # messaging area: Support/Ops/Owner can view; Warehouse cannot
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get(TEMPLATES).status_code == 200
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get(TEMPLATES).status_code == 403


def test_channel_config_is_settings_admin(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get(CHANNELS).status_code == 403
    api.force_authenticate(user=staff_factory("owner2@e.test", "Owner"))
    assert api.get(CHANNELS).status_code == 200


def test_drain_endpoint_and_log(api, staff_factory, campaign_factory, customer_factory):
    c = campaign_factory("A001", moq=10)
    cust = customer_factory("0245517788")
    order = paid_order(cust, c)
    fin.cancel_order(order, cust)                # queues refund -> outbox
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    r = api.post(DRAIN)
    assert r.status_code == 200 and r.data["processed"] >= 1
    assert api.get(LOG).data["count"] >= 2       # sms + push logged


def test_customer_sees_own_notifications(api, campaign_factory, customer_factory):
    c = campaign_factory("A002", moq=10)
    cust = customer_factory("0245517788")
    order = paid_order(cust, c)
    fin.cancel_order(order, cust)
    drain_outbox()
    api.force_authenticate(user=cust)
    r = api.get("/api/v1/shop/notifications/")
    assert r.status_code == 200 and len(r.data) >= 2
