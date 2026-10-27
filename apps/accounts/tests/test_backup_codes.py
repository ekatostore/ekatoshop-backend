"""Backup codes are SHOWN grouped ("3717-0672"); typed that way they must work - once."""
import pytest

from apps.accounts import services
from apps.accounts.models import StaffUser


@pytest.fixture
def staff(db):
    return StaffUser.objects.create_user(email="codes@e.test", password="Long-enough-pw-123", full_name="Ama")


def _shown(code):
    return f"{code[:4]}-{code[4:]}"


def test_a_backup_code_typed_as_shown_works_once(staff):
    codes = services.generate_backup_codes(staff, 3)
    assert services.consume_backup_code(staff, _shown(codes[0])) is True        # "3717-0672"
    assert services.consume_backup_code(staff, _shown(codes[0])) is False       # used up
    assert services.consume_backup_code(staff, f" {codes[1][:4]} {codes[1][4:]} ") is True   # spaces
    assert services.consume_backup_code(staff, codes[2]) is True                # plain digits


def test_wrong_or_empty_codes_fail(staff):
    services.generate_backup_codes(staff, 2)
    assert services.consume_backup_code(staff, "0000-0000") is False
    assert services.consume_backup_code(staff, " - ") is False


def test_normalize_code():
    assert services.normalize_code("3717-0672") == "37170672"
    assert services.normalize_code(" 123 456 ") == "123456"
