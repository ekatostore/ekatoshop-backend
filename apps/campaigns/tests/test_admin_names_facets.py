"""Admin campaign detail exposes related names; facet counts for the list."""
import pytest

pytestmark = pytest.mark.django_db


def test_campaign_admin_exposes_related_names(api, owner, draft_campaign):
    api.force_authenticate(user=owner)
    r = api.get(f"/api/v1/campaigns/campaigns/{draft_campaign.id}/")
    assert r.status_code == 200
    assert r.data["product_title"] == "HP 250 G9"
    assert r.data["supplier_name"] == "Vinsic"
    assert r.data["category_name"] == "Laptops"


def test_campaign_facets(api, owner, draft_campaign):
    api.force_authenticate(user=owner)
    r = api.get("/api/v1/campaigns/campaigns/facets/")
    assert r.status_code == 200
    assert isinstance(r.data["status"], dict)
    assert any(c["name"] == "Laptops" for c in r.data["category"])
    assert any(s["name"] == "Vinsic" for s in r.data["supplier"])
