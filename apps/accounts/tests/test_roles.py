import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser

pytestmark = pytest.mark.django_db
ROLES = "/api/v1/auth/staff/roles/"


def _staff(email, role):
    return StaffUser.objects.create_user(email=email, full_name="X",
                                         password="pw-xxxxxxxxxx",
                                         role=Role.objects.get(name=role))


def test_list_roles_returns_permission_matrix():
    api = APIClient()
    api.force_authenticate(user=_staff("owner@e.test", "Owner"))
    r = api.get(ROLES)
    assert r.status_code == 200
    fin = next(x for x in r.data["results"] if x["name"] == "Finance")
    assert fin["permissions"]["ledger_finance"] == "edit"   # Finance acts on money
    assert fin["permissions"]["campaigns"] in {"none", "view"}  # not edit on campaigns


def test_roles_are_settings_admin_only():
    api = APIClient()
    api.force_authenticate(user=_staff("ops@e.test", "Ops manager"))
    assert api.get(ROLES).status_code == 403


def test_create_custom_role_with_permissions():
    api = APIClient()
    api.force_authenticate(user=_staff("owner2@e.test", "Owner"))
    r = api.post(ROLES, {"name": "Analyst", "description": "read-only",
                         "permissions": {"orders_customers": "view",
                                         "ledger_finance": "view"}}, format="json")
    assert r.status_code == 201
    assert r.data["permissions"]["orders_customers"] == "view"
    assert r.data["permissions"]["campaigns"] == "none"
