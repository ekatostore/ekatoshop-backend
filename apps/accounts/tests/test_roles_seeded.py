import pytest
from django.db import IntegrityError, transaction

from apps.accounts.enums import SystemRole
from apps.accounts.models import Role, RolePermission

pytestmark = pytest.mark.django_db


def test_all_system_roles_present():
    names = set(Role.objects.filter(is_system=True).values_list("name", flat=True))
    assert names == {r.value for r in SystemRole}


def test_owner_has_all_areas():
    owner = Role.objects.get(name="Owner")
    assert owner.permissions.count() == 8   # + purchase_orders
    assert all(p.can_view and p.can_create and p.can_edit and p.can_approve
               for p in owner.permissions.all())


def test_finance_owns_money_areas():
    fin = Role.objects.get(name="Finance")
    for area in ("ledger_finance", "refunds_payouts"):
        p = fin.permissions.get(area=area)
        assert p.can_create and p.can_approve


def test_role_area_unique_constraint():
    ops = Role.objects.get(name="Ops manager")
    with pytest.raises(IntegrityError), transaction.atomic():
        RolePermission.objects.create(role=ops, area="campaigns")  # dup (role, area)
