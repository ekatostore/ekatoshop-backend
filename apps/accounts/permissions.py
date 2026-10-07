"""
Authorization layer.

Two things live here:
  1. The editable Role x Area x {view,create,edit,approve} matrix check.
  2. The HARD, non-negotiable money-movement guard: create/approve in the
     refunds_payouts or ledger_finance areas is Owner/Finance only, enforced
     in code independent of whatever the matrix rows say. A mis-set matrix row
     can never grant money movement to Ops/Support/Warehouse.
"""
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from .enums import PermissionAction, PermissionArea, SystemRole

MONEY_AREAS = {PermissionArea.REFUNDS_PAYOUTS, PermissionArea.LEDGER_FINANCE}
# Money policy: refunds & payouts create/edit/approve and ledger create/approve
# are only for roles with can_move_money, whatever the matrix says.
MONEY_RULES = {
    PermissionArea.REFUNDS_PAYOUTS: {PermissionAction.CREATE, PermissionAction.EDIT,
                                     PermissionAction.APPROVE},
    PermissionArea.LEDGER_FINANCE: {PermissionAction.CREATE, PermissionAction.APPROVE},
}
MONEY_ACTIONS = {PermissionAction.CREATE, PermissionAction.APPROVE}  # kept for imports
MONEY_ROLES = {SystemRole.OWNER, SystemRole.FINANCE}

_METHOD_ACTION = {
    "GET": PermissionAction.VIEW,
    "HEAD": PermissionAction.VIEW,
    "OPTIONS": PermissionAction.VIEW,
    "POST": PermissionAction.CREATE,
    "PUT": PermissionAction.EDIT,
    "PATCH": PermissionAction.EDIT,
    "DELETE": PermissionAction.EDIT,
}


def can_move_money(staff) -> bool:
    """The hard guard: superusers, or a role flagged can_move_money (seeded on
    Owner and Finance)."""
    if staff is None or not getattr(staff, "is_authenticated", False):
        return False
    if getattr(staff, "is_superuser", False):
        return True
    role = getattr(staff, "role", None) if getattr(staff, "role_id", None) else None
    return bool(role and role.can_move_money)


def money_policy_allows(role, area, action) -> bool:
    """The matrix can't grant money actions to a role without can_move_money."""
    rules = MONEY_RULES.get(PermissionArea(area))
    return not (rules and PermissionAction(action) in rules and not role.can_move_money)


def ensure_can_move_money(staff):
    if not can_move_money(staff):
        raise PermissionDenied("Money movement requires a role that can move money "
                               "(Owner or Finance).")


def has_area_permission(staff, area, action) -> bool:
    """Check the editable matrix, then apply the hard money guard on top."""
    if staff is None or not getattr(staff, "is_authenticated", False):
        return False
    action = PermissionAction(action)
    area = PermissionArea(area)

    # Hard guard wins regardless of matrix.
    if action in MONEY_RULES.get(area, ()) and not can_move_money(staff):
        return False

    if getattr(staff, "is_superuser", False):
        return True
    if not getattr(staff, "role_id", None):
        return False
    rp = staff.role.permissions.filter(area=area).first()
    if rp is None:
        return False
    return getattr(rp, f"can_{action.value}", False)


class RoleAreaPermission(BasePermission):
    """
    Gate a viewset by an area. Set `required_area` on the view; the HTTP
    method maps to an action. Views needing the 'approve' action check it
    explicitly via has_area_permission(..., PermissionAction.APPROVE).
    """

    def has_permission(self, request, view):
        area = getattr(view, "required_area", None)
        if area is None:
            return bool(getattr(request.user, "is_authenticated", False))
        action = _METHOD_ACTION.get(request.method, PermissionAction.VIEW)
        return has_area_permission(request.user, area, action)


class MoneyMovementPermission(BasePermission):
    """Attach to any endpoint that releases funds, refunds, or pays out."""

    def has_permission(self, request, view):
        return can_move_money(request.user)


class IsCustomer(BasePermission):
    """Endpoint is for an authenticated customer principal (not staff)."""

    def has_permission(self, request, view):
        from .models import Customer
        return isinstance(request.user, Customer)


# Reachable before two-step verification is set up: profile, sign-out, sessions and the
# 2FA / authenticator / backup-code setup screens - so nobody is locked out.
TWO_FACTOR_OPEN_PATHS = tuple(f"/api/v1/auth/staff/{p}" for p in (
    "me", "logout", "sessions", "2fa", "totp", "authenticator", "backup", "profile", "password")) + (
    "/api/v1/ops/me/",   # the person's own notification settings and sign-in history (Account page)
)


class IsStaff(BasePermission):
    """Endpoint is for an authenticated staff principal - who has set up two-step
    verification when STAFF_2FA_REQUIRED (the default)."""

    def has_permission(self, request, view):
        from django.conf import settings
        from rest_framework.exceptions import PermissionDenied

        from .models import StaffUser
        if not isinstance(request.user, StaffUser):
            return False
        if (getattr(settings, "STAFF_2FA_REQUIRED", True) and not request.user.two_factor_enabled
                and not request.path.startswith(TWO_FACTOR_OPEN_PATHS)):
            raise PermissionDenied(detail={"code": "two_factor_required",
                                           "detail": "Turn on two-step verification to continue (Account -> Security)."})
        return True


def staff_permissions(staff):
    """Full {area: {view, create, edit, approve}} matrix for a staff principal,
    reflecting the role rows, superuser override, and the hard money guard."""
    return {
        area.value: {
            act.value: has_area_permission(staff, area, act)
            for act in PermissionAction
        }
        for area in PermissionArea
    }
