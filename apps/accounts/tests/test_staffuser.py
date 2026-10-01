import pytest

from apps.accounts.models import StaffUser


@pytest.mark.django_db
def test_create_staffuser_hashes_password():
    u = StaffUser.objects.create_user(email="a@ekato.test", full_name="A", password="s3cret-pass")
    assert u.email == "a@ekato.test"
    assert u.password != "s3cret-pass"
    assert u.check_password("s3cret-pass")
    assert not u.is_staff


@pytest.mark.django_db
def test_create_superuser_flags():
    u = StaffUser.objects.create_superuser(email="root@ekato.test", full_name="Root", password="x")
    assert u.is_staff and u.is_superuser
