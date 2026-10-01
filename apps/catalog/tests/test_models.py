import pytest
from django.db import IntegrityError, transaction

from apps.catalog.models import Category

pytestmark = pytest.mark.django_db


def test_product_str_and_defaults(product):
    assert product.sku_code in str(product)
    assert product.is_active is True
    assert product.specs == {} and product.title_translations == {}


def test_category_hierarchy(category, duty):
    child = Category.objects.create(name="Ultrabooks", parent=category, duty_class=duty)
    assert child.parent == category
    assert category.children.count() == 1


def test_supplier_categories_m2m(supplier, category):
    supplier.categories.add(category)
    assert category.suppliers.first() == supplier


def test_unique_category_name_within_parent(category, duty):
    with pytest.raises(IntegrityError), transaction.atomic():
        Category.objects.create(name="Laptops", parent=None, duty_class=duty)
