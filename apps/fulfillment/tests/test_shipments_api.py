import pytest

pytestmark = pytest.mark.django_db

SHIP = "/api/v1/fulfillment/shipments/"


def _staff(api, staff_factory, role, email):
    api.force_authenticate(user=staff_factory(email, role))


def test_ops_creates_shipment_warehouse_cannot(api, staff_factory, issued):
    campaign, po, order = issued
    body = {"mode": "sea", "route_origin": "SZ", "route_destination": "Tema",
            "po_ids": [str(po.id)]}
    _staff(api, staff_factory, "Warehouse", "wh@e.test")
    assert api.post(SHIP, body, format="json").status_code == 403   # no create
    _staff(api, staff_factory, "Ops manager", "ops@e.test")
    r = api.post(SHIP, body, format="json")
    assert r.status_code == 201 and r.data["order_count"] == 1


def test_warehouse_advances_stage_support_cannot(api, staff_factory, issued):
    campaign, po, order = issued
    _staff(api, staff_factory, "Ops manager", "ops2@e.test")
    sid = api.post(SHIP, {"mode": "sea", "route_origin": "SZ", "route_destination": "Tema",
                          "po_ids": [str(po.id)]}, format="json").data["id"]
    adv = f"{SHIP}{sid}/advance-stage/"
    # Warehouse (shipments edit) advances -> delivered fans out
    _staff(api, staff_factory, "Warehouse", "wh2@e.test")
    assert api.post(adv, {"to_stage": "delivered"}, format="json").status_code == 200
    order.refresh_from_db()
    assert order.status == "delivered"
    # Support (view only) cannot advance
    _staff(api, staff_factory, "Support", "sup@e.test")
    assert api.post(adv, {"to_stage": "delivered"}, format="json").status_code == 403


def test_exception_flag(api, staff_factory, issued):
    campaign, po, order = issued
    _staff(api, staff_factory, "Ops manager", "ops3@e.test")
    sid = api.post(SHIP, {"mode": "air", "route_origin": "SZ", "route_destination": "Accra",
                          "po_ids": [str(po.id)]}, format="json").data["id"]
    _staff(api, staff_factory, "Warehouse", "wh3@e.test")
    r = api.post(f"{SHIP}{sid}/exception/",
                 {"flagged": True, "note": "Held at customs"}, format="json")
    assert r.status_code == 200 and r.data["exception_flag"] is True
