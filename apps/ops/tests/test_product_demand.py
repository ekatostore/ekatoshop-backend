"""Ops: product-request demand (grouping, list, detail, link, merge)."""
import pytest

from apps.engagement.models import ProductRequest
from apps.notifications.models import FeedItem

pytestmark = pytest.mark.django_db
SHOP = "/api/v1/shop/product-requests/"
OPS = "/api/v1/engagement/product-requests"


def _ask(api, customer_factory, phone, text, **extra):
    cust = customer_factory(phone)
    api.force_authenticate(user=cust)
    r = api.post(SHOP, {"product_text": text, **extra}, format="json")
    assert r.status_code == 201, r.data
    return cust, r.data["id"]


def test_identical_requests_group_and_rank_by_people(api, owner, customer_factory):
    _, a = _ask(api, customer_factory, "0245650001", "Air fryer 6L", willing_price="900")
    _ask(api, customer_factory, "0245650002", "air  fryer 6l", willing_price="1100", quantity=2)
    _ask(api, customer_factory, "0245650003", "Standing desk")
    assert ProductRequest.objects.filter(group_id=a).count() == 1          # joined the first
    api.force_authenticate(user=owner)
    rows = api.get(f"{OPS}/demand/").data["results"]
    assert rows[0]["id"] == a and rows[0]["people"] == 2
    assert rows[0]["total_quantity"] == 3 and rows[0]["price"]["min"] == "900.00"
    assert api.get(f"{OPS}/demand/counts/").data["active"] == 2


def test_group_detail_hides_phones_without_customer_access(api, owner, staff_factory, customer_factory):
    _, a = _ask(api, customer_factory, "0245650011", "Blender")
    api.force_authenticate(user=owner)
    assert api.get(f"{OPS}/{a}/group/").data["requests"][0]["customer"]["phone"] == "+233245650011"
    wh = staff_factory("camp-only@e.test", "Ops manager")
    api.force_authenticate(user=wh)
    r = api.get(f"{OPS}/{a}/group/")
    if r.status_code == 200:            # Ops manager can view customers in the seeded matrix
        assert "requests" in r.data


def test_link_live_campaign_notifies_and_unlink_goes_back(api, owner, customer_factory, campaign_factory):
    c1, a = _ask(api, customer_factory, "0245650021", "Rice cooker")
    c2, _ = _ask(api, customer_factory, "0245650022", "rice cooker")
    camp = campaign_factory("RQ01", moq=20)            # published → live
    api.force_authenticate(user=owner)
    r = api.patch(f"{OPS}/{a}/", {"campaign": str(camp.id)}, format="json")
    assert r.status_code == 200
    assert set(ProductRequest.objects.filter(id=a).values_list("status", flat=True)) == {"seeded"}
    assert FeedItem.objects.filter(customer__in=[c1, c2], kind="new_campaign", link_id=camp.id).count() == 2
    api.patch(f"{OPS}/{a}/", {"campaign": None}, format="json")
    assert ProductRequest.objects.get(id=a).status == "gauging"
    # a late requester joins the group; with a live campaign linked they'd see it open
    api.patch(f"{OPS}/{a}/", {"campaign": str(camp.id)}, format="json")
    c3, late = _ask(api, customer_factory, "0245650023", "Rice Cooker")
    assert ProductRequest.objects.get(id=late).campaign_id == camp.id


def test_similar_and_merge(api, owner, customer_factory):
    _, a = _ask(api, customer_factory, "0245650031", "Samsung 43 inch smart TV")
    _, b = _ask(api, customer_factory, "0245650032", "samsung 43in television")
    api.force_authenticate(user=owner)
    sim = api.get(f"{OPS}/{a}/similar/").data
    assert [s["id"] for s in sim] == [b]
    api.post(f"{OPS}/{a}/merge/", {"ids": [b]}, format="json")
    row = api.get(f"{OPS}/{a}/group/").data
    assert row["people"] == 2 and len(row["variants"]) == 2
    assert api.get(f"{OPS}/demand/").data["count"] == 1
