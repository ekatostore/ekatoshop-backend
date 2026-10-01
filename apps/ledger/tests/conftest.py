import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def staff_factory(db):
    def _make(email, role):
        return StaffUser.objects.create_user(
            email=email, full_name="T", password="pw-xxxxxxxxxx",
            role=Role.objects.get(name=role))
    return _make
