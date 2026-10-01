import pytest

pytestmark = pytest.mark.django_db

SHOP = "/api/v1/shop/orders/"


def test_checkout_is_idempotent_by_key(api, customer, live_campaign, tier):
    api.force_authenticate(user=customer)
    body = {"campaign_id": str(live_campaign.id), "tier_id": str(tier.id), "quantity": 1,
            "region": "Greater Accra"}
    r1 = api.post(SHOP, body, format="json", HTTP_IDEMPOTENCY_KEY="abc-123")
    assert r1.status_code == 201
    r2 = api.post(SHOP, body, format="json", HTTP_IDEMPOTENCY_KEY="abc-123")
    assert r2.status_code == 200                       # replay -> not created again
    assert r1.data["order"]["id"] == r2.data["order"]["id"]
    from apps.orders.models import Order
    assert Order.objects.filter(customer=customer).count() == 1   # exactly one order


def test_without_key_two_posts_make_two_orders(api, customer, live_campaign, tier):
    api.force_authenticate(user=customer)
    body = {"campaign_id": str(live_campaign.id), "tier_id": str(tier.id), "quantity": 1,
            "region": "Greater Accra"}
    api.post(SHOP, body, format="json")
    api.post(SHOP, body, format="json")
    from apps.orders.models import Order
    assert Order.objects.filter(customer=customer).count() == 2   # no key -> no dedupe
