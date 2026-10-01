"""Profile photos: customers and staff."""
import pytest
from django.test import override_settings

pytestmark = pytest.mark.django_db
CLOUD = {"CLOUDINARY_CLOUD_NAME": "demo", "CLOUDINARY_UPLOAD_FOLDER": "ekatostore"}


def _url(kind, pid, name="me.jpg"):
    return f"https://res.cloudinary.com/demo/image/upload/v1/ekatostore/avatars/{kind}/{pid}/{name}"


@override_settings(**CLOUD)
def test_customer_avatar_set_reject_remove(api, customer_factory):
    cust = customer_factory("0245640001")
    other = customer_factory("0245640002")
    api.force_authenticate(user=cust)
    ok = api.patch("/api/v1/auth/customer/me/", {"avatar_url": _url("customers", cust.id)}, format="json")
    assert ok.status_code == 200 and ok.data["avatar_url"].endswith("/me.jpg")
    for bad in (_url("customers", other.id), "https://evil.test/x.jpg", _url("staff", cust.id)):
        r = api.patch("/api/v1/auth/customer/me/", {"avatar_url": bad}, format="json")
        assert r.status_code == 400, bad
    gone = api.patch("/api/v1/auth/customer/me/", {"avatar_url": ""}, format="json")
    assert gone.data["avatar_url"] is None
    assert api.get("/api/v1/auth/customer/me/").data["avatar_url"] is None


@override_settings(**CLOUD)
def test_staff_avatar_and_folder_signing(api, owner, monkeypatch):
    seen = {}

    def fake_sign(folder, extra=None):
        seen.update(folder=folder, extra=extra)
        return {"folder": folder, "signature": "x", **(extra or {})}
    monkeypatch.setattr("apps.common.cloudinary.build_upload_signature", fake_sign)
    api.force_authenticate(user=owner)
    r = api.post("/api/v1/platform/uploads/sign/", {"folder": "avatars"}, format="json")
    assert r.status_code == 200 and seen["folder"] == f"ekatostore/avatars/staff/{owner.id}"
    assert "jpg" in seen["extra"]["allowed_formats"]
    ok = api.patch("/api/v1/ops/me/account/", {"avatar_url": _url("staff", owner.id)}, format="json")
    assert ok.status_code == 200 and ok.data["avatar_url"]
    assert api.get("/api/v1/auth/staff/me/").data["avatar_url"] == ok.data["avatar_url"]
    bad = api.patch("/api/v1/ops/me/account/", {"avatar_url": _url("customers", owner.id)}, format="json")
    assert bad.status_code == 400


@override_settings(**CLOUD)
def test_customer_avatar_signing_folder(api, customer_factory, monkeypatch):
    seen = {}
    monkeypatch.setattr("apps.common.cloudinary.build_upload_signature",
                        lambda folder, extra=None: seen.update(folder=folder) or {"folder": folder})
    cust = customer_factory("0245640003")
    api.force_authenticate(user=cust)
    r = api.post("/api/v1/shop/uploads/sign/", {"purpose": "avatars"}, format="json")
    assert r.status_code == 200 and seen["folder"] == f"ekatostore/avatars/customers/{cust.id}"
