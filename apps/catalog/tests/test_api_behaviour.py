import pytest

from apps.catalog.models import Product

pytestmark = pytest.mark.django_db

PRODUCTS = "/api/v1/catalog/products/"


def test_product_delete_is_soft(api, staff_factory, product):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.delete(f"{PRODUCTS}{product.id}/")
    assert r.status_code == 204
    product.refresh_from_db()
    assert product.is_active is False                       # still in DB, deactivated
    assert Product.objects.filter(id=product.id).exists()


def test_filter_and_search(api, staff_factory, product, category, duty):
    from apps.catalog.models import Category
    other = Category.objects.create(name="Phones", duty_class=duty, sort_order=2)
    Product.objects.create(sku_code="PH-1", title="Pixel", category=other)
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.get(PRODUCTS, {"category": str(category.id)})
    assert r.data["count"] == 1 and r.data["results"][0]["sku_code"] == "LP-0042"
    r2 = api.get(PRODUCTS, {"search": "Pixel"})
    assert r2.data["count"] == 1 and r2.data["results"][0]["sku_code"] == "PH-1"


def test_supplier_lead_time_validation(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.post("/api/v1/catalog/suppliers/",
                 {"company_name": "X Co", "lead_time_min": 30, "lead_time_max": 10},
                 format="json")
    assert r.status_code == 400
