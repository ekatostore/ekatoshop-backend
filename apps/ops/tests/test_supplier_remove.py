"""Removing a supplier: refused with open POs, recorded in the audit log, restorable."""
from unittest.mock import MagicMock

import pytest

from apps.catalog.models import Supplier
from apps.platform.models import AuditLog

URL = "/api/v1/catalog/suppliers/"


@pytest.fixture
def supplier(db):
    return Supplier.objects.create(company_name="Guangzhou Washers Co")


@pytest.mark.django_db
def test_remove_and_restore_are_audited(api, owner, supplier):
    api.force_authenticate(user=owner)
    assert api.delete(f"{URL}{supplier.id}/").status_code == 204
    supplier.refresh_from_db()
    assert supplier.is_active is False
    assert AuditLog.objects.filter(action="supplier_removed", target_ref="Guangzhou Washers Co").exists()

    assert api.patch(f"{URL}{supplier.id}/", {"is_active": True}, format="json").status_code == 200
    supplier.refresh_from_db()
    assert supplier.is_active is True
    assert AuditLog.objects.filter(action="supplier_restored").exists()


@pytest.mark.django_db
def test_a_supplier_with_open_purchase_orders_stays(api, owner, supplier, monkeypatch):
    from apps.fulfillment.models import PurchaseOrder
    api.force_authenticate(user=owner)
    open_orders = MagicMock()
    open_orders.exclude.return_value.count.return_value = 2       # two POs not yet received
    monkeypatch.setattr(PurchaseOrder.objects, "filter", lambda **kw: open_orders)
    r = api.delete(f"{URL}{supplier.id}/")
    assert r.status_code == 409 and r.json()["code"] == "supplier_has_open_pos"
    assert "2 open purchase orders" in r.json()["detail"]
    supplier.refresh_from_db()
    assert supplier.is_active is True


@pytest.mark.django_db
def test_pickers_never_see_a_removed_supplier(api, owner, supplier):
    removed = Supplier.objects.create(company_name="Guangzhou Washers Co (duplicate)", is_active=False)
    api.force_authenticate(user=owner)

    def names(query=""):
        data = api.get(f"{URL}{query}").json()
        return {s["company_name"] for s in (data["results"] if isinstance(data, dict) else data)}

    assert removed.company_name not in names()                       # list
    assert removed.company_name not in names("?search=Guangzhou")    # the pickers' search
    assert removed.company_name in names("?include_removed=1")       # Ops > Suppliers > Show removed
    assert api.get(f"{URL}{removed.id}/").status_code == 200         # still openable, so it can be restored
