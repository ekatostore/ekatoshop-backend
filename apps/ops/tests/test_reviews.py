"""Verified reviews: only delivered buyers, one per order, photos from our folder,
shown on every group buy of the product; Ops can hide (audited)."""
import pytest

from apps.engagement.models import ProductReview
from apps.notifications.tests.conftest import paid_order
from apps.platform.models import AuditLog

SHOP_ORDERS = "/api/v1/shop/orders"
SHOP_CAMPAIGNS = "/api/v1/shop/campaigns"
STAFF = "/api/v1/engagement/reviews"


@pytest.fixture
def delivered(campaign_factory, customer_factory):
    buyer = customer_factory("0245690401")
    buyer.full_name = "Ama Owusu"
    buyer.save(update_fields=["full_name"])
    campaign = campaign_factory("RV01", moq=1)
    order = paid_order(buyer, campaign)
    order.status = "delivered"
    order.save(update_fields=["status"])
    return order


@pytest.mark.django_db
def test_a_delivered_buyer_reviews_and_it_shows_on_the_product(api, delivered):
    api.force_authenticate(user=delivered.customer)
    r = api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 5, "body": "Exactly as described."}, format="json")
    assert r.status_code == 200 and r.json()["rating"] == 5

    api.force_authenticate(user=None)
    page = api.get(f"{SHOP_CAMPAIGNS}/{delivered.campaign_id}/reviews/").json()
    assert page["summary"]["count"] == 1 and page["summary"]["average"] == 5.0
    assert page["results"][0]["author"] == "Ama O." and page["results"][0]["verified"] is True


@pytest.mark.django_db
def test_editing_keeps_one_review_per_order(api, delivered):
    api.force_authenticate(user=delivered.customer)
    api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 3}, format="json")
    api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 4, "body": "Better after a week."}, format="json")
    assert ProductReview.objects.filter(order=delivered).count() == 1
    assert ProductReview.objects.get(order=delivered).rating == 4


@pytest.mark.django_db
def test_only_after_delivery_and_only_your_own(api, delivered, customer_factory):
    delivered.status = "in_transit"
    delivered.save(update_fields=["status"])
    api.force_authenticate(user=delivered.customer)
    assert api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 5}, format="json").status_code == 400

    api.force_authenticate(user=customer_factory("0245690402"))
    assert api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 5}, format="json").status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [
    {"rating": 0}, {"rating": 6}, {"rating": 5, "body": "x" * 1001},
    {"rating": 5, "photos": ["https://example.com/a.jpg"]},
    {"rating": 5, "photos": ["https://res.cloudinary.com/x/image/upload/a.jpg"] * 5},
])
def test_bad_input_is_refused(api, delivered, payload):
    api.force_authenticate(user=delivered.customer)
    assert api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", payload, format="json").status_code == 400


@pytest.mark.django_db
def test_photos_from_the_buyers_own_folder_are_accepted(api, delivered, settings):
    settings.CLOUDINARY_CLOUD_NAME = "ekato"
    settings.CLOUDINARY_UPLOAD_FOLDER = "ekatostore"
    url = f"https://res.cloudinary.com/ekato/image/upload/v1/ekatostore/reviews/{delivered.customer_id}/unbox.jpg"
    api.force_authenticate(user=delivered.customer)
    r = api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 5, "photos": [url]}, format="json")
    assert r.status_code == 200 and r.json()["photos"] == [url]


@pytest.mark.django_db
def test_ops_can_hide_and_it_stays_hidden_when_edited(api, owner, delivered):
    api.force_authenticate(user=delivered.customer)
    review_id = api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 1, "body": "rude words"}, format="json").json()["id"]

    api.force_authenticate(user=owner)
    assert api.post(f"{STAFF}/{review_id}/hide/", {"reason": "Abusive"}, format="json").status_code == 200
    assert AuditLog.objects.filter(action="review_hidden").exists()

    api.force_authenticate(user=delivered.customer)
    api.put(f"{SHOP_ORDERS}/{delivered.id}/review/", {"rating": 2, "body": "edited"}, format="json")
    assert ProductReview.objects.get(id=review_id).status == "hidden"

    api.force_authenticate(user=None)
    assert api.get(f"{SHOP_CAMPAIGNS}/{delivered.campaign_id}/reviews/").json()["summary"]["count"] == 0
