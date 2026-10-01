import pytest

pytestmark = pytest.mark.django_db


def test_save_and_unsave_campaign(api, referrer, live_campaign):
    api.force_authenticate(user=referrer)
    r = api.post("/api/v1/shop/saved/", {"campaign": str(live_campaign.id)}, format="json")
    assert r.status_code == 201
    # idempotent save
    api.post("/api/v1/shop/saved/", {"campaign": str(live_campaign.id)}, format="json")
    lst = api.get("/api/v1/shop/saved/")
    assert lst.data["count"] == 1
    sid = lst.data["results"][0]["id"]
    assert api.delete(f"/api/v1/shop/saved/{sid}/").status_code == 204
    assert api.get("/api/v1/shop/saved/").data["count"] == 0


def test_product_request_create_and_admin_view(api, referrer, staff_factory):
    api.force_authenticate(user=referrer)
    r = api.post("/api/v1/shop/product-requests/",
                 {"product_text": "Ninja air fryer 5.5L", "quantity": 2,
                  "willing_price": "900.00"}, format="json")
    assert r.status_code == 201
    assert api.get("/api/v1/shop/product-requests/").data["count"] == 1
    # admin demand view: Ops (campaigns view) yes, Warehouse no
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get("/api/v1/engagement/product-requests/").status_code == 200
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get("/api/v1/engagement/product-requests/").status_code == 403


def test_restock_subscribe(api, referrer, live_campaign):
    api.force_authenticate(user=referrer)
    r = api.post("/api/v1/shop/restock/", {"campaign": str(live_campaign.id),
                 "channel": "sms"}, format="json")
    assert r.status_code == 201
    assert api.get("/api/v1/shop/restock/").data["count"] == 1


def test_customer_sees_only_own_engagement(api, referrer, referred, live_campaign):
    from apps.engagement.models import SavedCampaign
    SavedCampaign.objects.create(customer=referred, campaign=live_campaign)
    api.force_authenticate(user=referrer)
    assert api.get("/api/v1/shop/saved/").data["count"] == 0   # referrer sees none
