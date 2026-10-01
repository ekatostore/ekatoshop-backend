import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser
from apps.catalog.models import Category, DutyClass, Product, Supplier


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def staff_factory(db):
    def _make(email, role):
        return StaffUser.objects.create_user(
            email=email, full_name="T", password="pw-xxxxxxxxxx",
            role=Role.objects.get(name=role))
    return _make


@pytest.fixture
def duty(db):
    return DutyClass.objects.create(name="IT & computing", duty_rate=5)


@pytest.fixture
def category(duty):
    return Category.objects.create(name="Laptops", duty_class=duty, sort_order=1)


@pytest.fixture
def supplier(db):
    return Supplier.objects.create(company_name="Shenzhen Vinsic", min_order_qty=100)


@pytest.fixture
def product(category, supplier):
    return Product.objects.create(
        sku_code="LP-0042", title="HP 250 G9", category=category,
        default_supplier=supplier, landed_cost_last="3410.00")
