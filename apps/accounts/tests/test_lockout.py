import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser

pytestmark = pytest.mark.django_db

LOGIN = "/api/v1/auth/staff/login/"


@pytest.fixture
def api():
    return APIClient()


def test_staff_login_locks_out_after_failures(api):
    StaffUser.objects.create_user(email="s@e.test", full_name="S", password="Right-pass-123",
                                  role=Role.objects.get(name="Ops manager"))
    for _ in range(5):
        r = api.post(LOGIN, {"email": "s@e.test", "password": "wrong"}, format="json")
        assert r.status_code == 400
    # now locked, even the correct password is refused
    r = api.post(LOGIN, {"email": "s@e.test", "password": "Right-pass-123"}, format="json")
    assert r.status_code == 429
    u = StaffUser.objects.get(email="s@e.test")
    assert u.locked_until is not None
