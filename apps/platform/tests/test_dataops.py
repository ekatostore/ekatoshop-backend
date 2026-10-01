import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalog.models import Category, DutyClass, Product
from apps.platform.models import AuditLog, ExportJob
from apps.platform.tests.conftest import paid_order

pytestmark = pytest.mark.django_db

IMPORT = "/api/v1/platform/import/catalog/"
EXP_ORDERS = "/api/v1/platform/export/orders/"
EXP_CUST = "/api/v1/platform/export/customers/"
EXP_JOBS = "/api/v1/platform/export-jobs/"

CSV = (b"sku_code,title,category,landed_cost,warranty\n"
       b"LP-1,HP 250,Laptops,3400,12mo\n"
       b"LP-2,Dell 15,Laptops,3600,\n"
       b"BAD,Ghost,NoSuchCat,1,\n")


@pytest.fixture
def category(db):
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    return Category.objects.create(name="Laptops", duty_class=duty)


def test_catalog_import_upserts_and_reports_errors(api, staff_factory, category):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    f = SimpleUploadedFile("catalog.csv", CSV, content_type="text/csv")
    r = api.post(IMPORT, {"file": f}, format="multipart")
    assert r.status_code == 201
    assert r.data["created"] == 2 and len(r.data["errors"]) == 1   # bad category row
    assert Product.objects.filter(sku_code__in=["LP-1", "LP-2"]).count() == 2
    # re-import updates, never duplicates
    f2 = SimpleUploadedFile("catalog.csv", CSV, content_type="text/csv")
    r2 = api.post(IMPORT, {"file": f2}, format="multipart")
    assert r2.data["updated"] == 2 and r2.data["created"] == 0
    assert Product.objects.filter(sku_code="LP-1").count() == 1


def test_import_requires_campaigns_create(api, staff_factory, category):
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))   # view only
    f = SimpleUploadedFile("catalog.csv", CSV, content_type="text/csv")
    assert api.post(IMPORT, {"file": f}, format="multipart").status_code == 403


def test_orders_export_is_pii_logged(api, staff_factory, campaign_factory):
    c = campaign_factory("EX01", moq=50)
    paid_order(c)
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    plain = api.get(EXP_ORDERS)                      # default columns: no customer PII
    assert plain.status_code == 200 and b"customer_phone" not in plain.content
    r = api.get(EXP_ORDERS, {"columns": "order,status,customer_pii"})
    assert r.status_code == 200 and r["Content-Type"] == "text/csv"
    assert b"customer_phone" in r.content
    assert ExportJob.objects.filter(type="orders", includes_pii=True).exists()
    assert AuditLog.objects.filter(action="data_export", target_ref="orders").exists()


def test_customer_export_requires_edit(api, staff_factory):
    api.force_authenticate(user=staff_factory("sup2@e.test", "Support"))   # view only
    assert api.get(EXP_CUST).status_code == 403
    api.force_authenticate(user=staff_factory("ops3@e.test", "Ops manager"))  # edit
    r = api.get(EXP_CUST)
    assert r.status_code == 200
    assert AuditLog.objects.filter(action="data_export", target_ref="customers").exists()


def test_export_history_is_owner_only(api, staff_factory, campaign_factory):
    c = campaign_factory("EX02", moq=50)
    paid_order(c)
    from apps.platform import services
    services.export_orders_csv(actor=None)
    api.force_authenticate(user=staff_factory("ops4@e.test", "Ops manager"))
    assert api.get(EXP_JOBS).status_code == 403
    api.force_authenticate(user=staff_factory("owner9@e.test", "Owner"))
    assert api.get(EXP_JOBS).data["count"] >= 1
