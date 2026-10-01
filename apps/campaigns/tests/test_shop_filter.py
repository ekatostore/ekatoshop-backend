import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_public_shop_rejects_draft_status():
    api = APIClient()
    r = api.get("/api/v1/shop/campaigns/?status=draft")
    assert r.status_code == 400          # draft not an allowed public choice
    r2 = api.get("/api/v1/shop/campaigns/?status=cancelled")
    assert r2.status_code == 400
    r3 = api.get("/api/v1/shop/campaigns/?status=live")
    assert r3.status_code == 200         # visible status is fine
