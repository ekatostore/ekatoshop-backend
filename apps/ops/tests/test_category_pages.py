"""Category pages: permanent readable slugs and the shop lookup by slug."""
import pytest

from apps.catalog.models import Category, DutyClass


@pytest.fixture
def duty(db):
    return DutyClass.objects.first() or DutyClass.objects.create(name="General", duty_rate=20)


@pytest.mark.django_db
def test_slugs_come_from_names_and_survive_renames(duty):
    phones = Category.objects.create(name="Phones & Tablets", duty_class=duty)
    assert phones.slug == "phones-tablets"
    Category.objects.create(name="Accessories", duty_class=duty)
    child = Category.objects.create(name="Accessories", parent=phones)
    assert child.slug == "phones-tablets-accessories"      # a clash takes the parent's name first
    phones.name = "Mobile phones"
    phones.save()
    phones.refresh_from_db()
    assert phones.slug == "phones-tablets"                  # rename keeps the address


@pytest.mark.django_db
def test_category_page_lookup_counts_subcategories(client, campaign_factory):
    c = campaign_factory("CP01", moq=10)
    laptops = c.category
    sub = Category.objects.create(name="Ultrabooks", parent=laptops)
    other = campaign_factory("CP02", moq=10)
    other.category = sub
    other.save(update_fields=["category"])

    r = client.get(f"/api/v1/shop/categories/{laptops.slug}/")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == laptops.name and body["slug"] == laptops.slug
    assert body["campaign_count"] == 2                      # its own + the subcategory's
    assert body["parent"] is None
    assert body["children"] == [{"id": str(sub.id), "name": "Ultrabooks", "slug": sub.slug, "campaign_count": 1}]

    sub_page = client.get(f"/api/v1/shop/categories/{sub.slug}/").json()
    assert sub_page["parent"]["slug"] == laptops.slug


@pytest.mark.django_db
def test_hidden_or_unknown_categories_are_not_found(client, duty):
    hidden = Category.objects.create(name="Secret", duty_class=duty, is_visible=False)
    assert client.get(f"/api/v1/shop/categories/{hidden.slug}/").status_code == 404
    assert client.get("/api/v1/shop/categories/no-such-thing/").status_code == 404


@pytest.mark.django_db
def test_shop_lists_and_campaigns_carry_slugs(client, campaign_factory):
    c = campaign_factory("CP03", moq=10)
    cats = client.get("/api/v1/shop/categories/").json()
    assert any(row["slug"] == c.category.slug for row in cats)
    detail = client.get(f"/api/v1/shop/campaigns/{c.id}/").json()
    assert detail["category_slug"] == c.category.slug
