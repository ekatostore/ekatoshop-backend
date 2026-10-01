import pytest
from rest_framework.test import force_authenticate  # noqa: F401

pytestmark = pytest.mark.django_db

PRODUCTS = "/api/v1/catalog/products/"
DUTY = "/api/v1/catalog/duty-classes/"


def _auth(api, staff):
    api.force_authenticate(user=staff)
    return api


def test_ops_can_crud_products(api, staff_factory, category, supplier):
    _auth(api, staff_factory("ops@e.test", "Ops manager"))
    r = api.post(PRODUCTS, {"sku_code": "AF-01", "title": "Air Fryer",
                 "category": str(category.id), "default_supplier": str(supplier.id)},
                 format="json")
    assert r.status_code == 201
    assert api.get(PRODUCTS).status_code == 200


def test_support_can_view_but_not_create_products(api, staff_factory, product):
    _auth(api, staff_factory("sup@e.test", "Support"))
    assert api.get(PRODUCTS).status_code == 200            # campaigns view
    r = api.post(PRODUCTS, {"sku_code": "X-1", "title": "X",
                 "category": str(product.category_id)}, format="json")
    assert r.status_code == 403                            # no campaigns create


def test_warehouse_cannot_view_products(api, staff_factory, product):
    _auth(api, staff_factory("wh@e.test", "Warehouse"))
    assert api.get(PRODUCTS).status_code == 403            # no campaigns view


def test_dutyclass_requires_settings_admin(api, staff_factory):
    _auth(api, staff_factory("ops2@e.test", "Ops manager"))
    r = api.post(DUTY, {"name": "Electronics", "duty_rate": "10.00"}, format="json")
    assert r.status_code == 403                            # settings_admin only
    api.force_authenticate(user=staff_factory("owner@e.test", "Owner"))
    r2 = api.post(DUTY, {"name": "Electronics", "duty_rate": "10.00"}, format="json")
    assert r2.status_code == 201


def test_anonymous_denied(api, product):
    assert api.get(PRODUCTS).status_code in (401, 403)
