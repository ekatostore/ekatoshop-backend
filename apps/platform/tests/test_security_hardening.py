"""Security review (2026-10): each finding's fix, proven."""
from types import SimpleNamespace

import pytest
from django.test import override_settings

from apps.accounts import services
from apps.accounts.models import Role, StaffInvitation
from apps.common.spreadsheet import safe_cell, safe_row

INVITE = "/api/v1/auth/staff/invite/"
RESET = "/api/v1/auth/staff/password-reset/confirm/"


# 1 + 9: Django admin (password-only, no 2FA) and the API map are off in production.
@pytest.mark.django_db
def test_admin_and_api_docs_are_not_served(client):
    assert client.get("/admin/").status_code == 404
    assert client.get("/api/v1/schema/").status_code == 404
    assert client.get("/api/v1/docs/").status_code == 404


# 3: only an Owner can invite someone into a money-moving / Owner role.
@pytest.mark.django_db
def test_only_an_owner_invites_into_money_roles(api, owner, staff_factory, monkeypatch):
    # A manager who CAN manage staff (settings area) but isn't an Owner - the attacker.
    monkeypatch.setattr("apps.accounts.permissions.RoleAreaPermission.has_permission", lambda *a: True)
    manager = staff_factory("mgr@e.test", "Ops manager")
    owner_role = Role.objects.get(name="Owner")
    api.force_authenticate(user=manager)
    r = api.post(INVITE, {"email": "second@e.test", "role_id": str(owner_role.id)}, format="json")
    assert r.status_code == 403 and not StaffInvitation.objects.filter(email="second@e.test").exists()
    api.force_authenticate(user=owner)
    r = api.post(INVITE, {"email": "second@e.test", "role_id": str(owner_role.id)}, format="json")
    assert r.status_code < 300 and StaffInvitation.objects.filter(email="second@e.test").exists()


# 7: a reset link works once - it dies when the password changes.
@pytest.mark.django_db
def test_reset_link_works_only_once(api, owner):
    token = services.make_signed_token({"sid": str(owner.id), "pw": services.password_fingerprint(owner)},
                                       salt="staff-reset")
    assert api.post(RESET, {"token": token, "new_password": "A-new-password-123!"}, format="json").status_code < 300
    again = api.post(RESET, {"token": token, "new_password": "Another-password-456!"}, format="json")
    assert again.status_code == 400
    old_style = services.make_signed_token({"sid": str(owner.id)}, salt="staff-reset")   # no fingerprint
    assert api.post(RESET, {"token": old_style, "new_password": "Third-password-789!"}, format="json").status_code == 400


# 6: request photos must be the buyer's own upload.
@pytest.mark.django_db
@override_settings(CLOUDINARY_CLOUD_NAME="demo", CLOUDINARY_UPLOAD_FOLDER="ekatostore")
def test_request_photo_must_be_the_buyers_own_upload():
    from apps.engagement.serializers import ProductRequestSerializer
    me = SimpleNamespace(user=SimpleNamespace(id="c-1"))
    s = ProductRequestSerializer(context={"request": me})
    ok = "https://res.cloudinary.com/demo/image/upload/v1/ekatostore/requests/c-1/a.jpg"
    assert s.validate_photo_url(ok) == ok
    for bad in ("https://evil.example/pixel.gif",
                "https://res.cloudinary.com/demo/image/upload/v1/ekatostore/requests/someone-else/a.jpg",
                "http://res.cloudinary.com/demo/image/upload/v1/ekatostore/requests/c-1/a.jpg"):
        with pytest.raises(Exception):
            s.validate_photo_url(bad)


# 8: spreadsheet formula injection.
def test_spreadsheet_cells_cant_run_formulas():
    assert safe_cell('=HYPERLINK("https://evil","Click")').startswith("'=")
    assert [safe_cell(x) for x in ("+233", "-5", "@SUM(A1)", "\tx")] == ["'+233", "'-5", "'@SUM(A1)", "'\tx"]
    assert safe_row(["Ama", 12, None, "=1+1"]) == ["Ama", 12, None, "'=1+1"]
