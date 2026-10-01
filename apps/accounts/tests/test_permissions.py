import pytest
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from apps.accounts.enums import PermissionAction, PermissionArea
from apps.accounts.models import Role, RolePermission, StaffUser
from apps.accounts.permissions import (
    MoneyMovementPermission,
    RoleAreaPermission,
    can_move_money,
    has_area_permission,
)

pytestmark = pytest.mark.django_db


def staff_with_role(email, role_name):
    role = Role.objects.get(name=role_name)
    return StaffUser.objects.create_user(email=email, full_name="T", password="x", role=role)


def test_matrix_grants_expected_actions():
    ops = staff_with_role("ops@e.test", "Ops manager")
    assert has_area_permission(ops, PermissionArea.CAMPAIGNS, PermissionAction.CREATE)
    assert has_area_permission(ops, PermissionArea.SHIPMENTS, PermissionAction.EDIT)
    # Ops can view refunds but cannot create in orders? orders create is allowed:
    assert has_area_permission(ops, PermissionArea.ORDERS_CUSTOMERS, PermissionAction.CREATE)


def test_warehouse_is_shipment_only():
    wh = staff_with_role("wh@e.test", "Warehouse")
    assert has_area_permission(wh, PermissionArea.SHIPMENTS, PermissionAction.EDIT)
    assert not has_area_permission(wh, PermissionArea.CAMPAIGNS, PermissionAction.VIEW)
    assert not has_area_permission(wh, PermissionArea.ORDERS_CUSTOMERS, PermissionAction.VIEW)


def test_money_guard_allows_owner_and_finance():
    fin = staff_with_role("fin@e.test", "Finance")
    owner = staff_with_role("own@e.test", "Owner")
    assert can_move_money(fin)
    assert can_move_money(owner)
    assert has_area_permission(fin, PermissionArea.REFUNDS_PAYOUTS, PermissionAction.APPROVE)


def test_money_guard_blocks_ops_support_warehouse():
    for name in ("Ops manager", "Support", "Warehouse"):
        s = staff_with_role(f"{name}@e.test".replace(" ", ""), name)
        assert not can_move_money(s)
        assert not has_area_permission(s, PermissionArea.REFUNDS_PAYOUTS, PermissionAction.CREATE)
        assert not has_area_permission(s, PermissionArea.LEDGER_FINANCE, PermissionAction.APPROVE)


def test_matrix_cannot_override_money_guard():
    """Even if someone flips the matrix, the hard guard still blocks."""
    rogue = Role.objects.create(name="RogueOps", is_system=False)
    RolePermission.objects.create(
        role=rogue, area=PermissionArea.REFUNDS_PAYOUTS,
        can_view=True, can_create=True, can_edit=True, can_approve=True,
    )
    s = StaffUser.objects.create_user(email="rogue@e.test", full_name="R",
                                      password="x", role=rogue)
    assert not can_move_money(s)
    assert not has_area_permission(s, PermissionArea.REFUNDS_PAYOUTS, PermissionAction.CREATE)
    assert not has_area_permission(s, PermissionArea.REFUNDS_PAYOUTS, PermissionAction.APPROVE)


def test_superuser_bypasses_matrix():
    su = StaffUser.objects.create_superuser(email="su@e.test", full_name="S", password="x")
    assert can_move_money(su)
    assert has_area_permission(su, PermissionArea.SETTINGS_ADMIN, PermissionAction.APPROVE)


def test_no_role_denies_everything():
    s = StaffUser.objects.create_user(email="norole@e.test", full_name="N", password="x")
    assert not has_area_permission(s, PermissionArea.CAMPAIGNS, PermissionAction.VIEW)
    assert not can_move_money(s)


# --- DRF permission class integration ---
class _CampaignView(APIView):
    required_area = PermissionArea.CAMPAIGNS
    permission_classes = [RoleAreaPermission]

    def get(self, request):
        return Response({"ok": True})

    def post(self, request):
        return Response({"ok": True})


def test_drf_role_area_permission():
    factory = APIRequestFactory()
    ops = staff_with_role("opsview@e.test", "Ops manager")
    support = staff_with_role("supview@e.test", "Support")

    view = _CampaignView.as_view()
    req = factory.post("/campaigns/")
    force_authenticate(req, user=ops)
    assert view(req).status_code == 200          # Ops can create campaigns

    req = factory.post("/campaigns/")
    force_authenticate(req, user=support)
    assert view(req).status_code == 403          # Support cannot create campaigns

    req = factory.get("/campaigns/")
    force_authenticate(req, user=support)
    assert view(req).status_code == 200          # Support can view campaigns


class _RefundView(APIView):
    permission_classes = [MoneyMovementPermission]

    def post(self, request):
        return Response({"ok": True})


def test_drf_money_permission_blocks_non_finance():
    factory = APIRequestFactory()
    view = _RefundView.as_view()
    ops = staff_with_role("opsmoney@e.test", "Ops manager")
    fin = staff_with_role("finmoney@e.test", "Finance")

    req = factory.post("/refunds/")
    force_authenticate(req, user=ops)
    assert view(req).status_code == 403

    req = factory.post("/refunds/")
    force_authenticate(req, user=fin)
    assert view(req).status_code == 200
