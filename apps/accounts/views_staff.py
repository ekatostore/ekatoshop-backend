"""Admin users (Settings → Users): list, role change, suspend/reactivate,
invite resend/cancel. settings_admin area; every action is audit-logged."""
import secrets

from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import StaffTokenAuthentication
from .enums import InvitationStatus
from .models import Role, StaffInvitation, StaffSession, StaffUser
from .permissions import IsStaff, can_move_money, has_area_permission
from apps.common.links import staff_link


def _require(user, action):
    if not has_area_permission(user, "settings_admin", action):
        raise PermissionDenied(f"You lack '{action}' on settings & admin users.")


def _audit(request, action, *, target_type, target_id, ref, **meta):
    from apps.platform.services import record_audit
    record_audit(action, actor=request.user, target_type=target_type, target_id=target_id,
                 target_ref=ref, metadata=meta)


def _is_owner(user):
    return user.is_superuser or (can_move_money(user) and user.role_name == "Owner")


class StaffUsersView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Auth · Staff"], summary="Staff users (incl. pending invites)", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        _require(request.user, "view")
        last = dict(StaffSession.objects.values("staff").annotate(t=Max("last_active_at"))
                    .values_list("staff", "t"))
        rows = [{"id": str(u.id), "full_name": u.full_name, "email": u.email,
                 "avatar_url": u.avatar_url or None,
                 "role_id": str(u.role_id) if u.role_id else None,
                 "role_name": u.role.name if u.role_id else None,
                 "status": "active" if u.is_active else "suspended",
                 "two_factor_enabled": u.two_factor_enabled,
                 "last_active_at": last.get(u.id)}
                for u in StaffUser.objects.select_related("role").order_by("full_name")]
        for inv in (StaffInvitation.objects.filter(status=InvitationStatus.INVITED,
                                                   expires_at__gt=timezone.now())
                    .select_related("role").order_by("-created_at")):
            rows.append({"id": str(inv.id), "full_name": "", "email": inv.email,
                         "role_id": str(inv.role_id), "role_name": inv.role.name,
                         "status": "invited", "invite_expires_at": inv.expires_at,
                         "last_active_at": None})
        return Response(rows)


class _RoleIn(serializers.Serializer):
    role_id = serializers.UUIDField()


class StaffUserRoleView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Auth · Staff"], summary="Change a staff member's role",
                   request=_RoleIn, responses=OpenApiTypes.OBJECT)
    def post(self, request, staff_id):
        _require(request.user, "edit")
        user = get_object_or_404(StaffUser, id=staff_id)
        ser = _RoleIn(data=request.data)
        ser.is_valid(raise_exception=True)
        role = get_object_or_404(Role, id=ser.validated_data["role_id"])
        old = user.role
        if (role.can_move_money or (old and old.can_move_money)) and not _is_owner(request.user):
            raise PermissionDenied("Only an Owner can grant or remove a money role.")
        if old and old.name == "Owner" and role.name != "Owner" and \
                StaffUser.objects.filter(role=old, is_active=True).count() <= 1:
            raise ValidationError({"role_id": "This is the last active Owner."})
        user.role = role
        user.save(update_fields=["role"])
        _audit(request, "staff_role_changed", target_type="staff", target_id=user.id,
               ref=user.email, old=old.name if old else None, new=role.name)
        return Response({"id": str(user.id), "role_id": str(role.id), "role_name": role.name})


class StaffUserStatusView(APIView):
    """POST .../suspend/ or .../reactivate/ (action from the URL)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    action_name = "suspend"

    @extend_schema(tags=["Auth · Staff"], summary="Suspend / reactivate a staff member",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, staff_id):
        _require(request.user, "edit")
        user = get_object_or_404(StaffUser, id=staff_id)
        suspend = self.action_name == "suspend"
        if suspend and user.id == request.user.id:
            raise ValidationError({"detail": "You can't suspend yourself."})
        if suspend and user.role_id and user.role.name == "Owner" and \
                StaffUser.objects.filter(role=user.role, is_active=True).count() <= 1:
            raise ValidationError({"detail": "This is the last active Owner."})
        if user.role_id and user.role.can_move_money and not _is_owner(request.user):
            raise PermissionDenied("Only an Owner can suspend or reactivate a money role.")
        user.is_active = not suspend
        user.save(update_fields=["is_active"])
        revoked = 0
        if suspend:
            revoked = StaffSession.objects.filter(staff=user, revoked_at__isnull=True) \
                .update(revoked_at=timezone.now())
        _audit(request, "staff_suspended" if suspend else "staff_reactivated",
               target_type="staff", target_id=user.id, ref=user.email, sessions_revoked=revoked)
        return Response({"id": str(user.id), "status": "suspended" if suspend else "active",
                         "sessions_revoked": revoked})


class InviteResendView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Auth · Staff"], summary="Resend an invite (new link, 72 h)",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, invite_id):
        _require(request.user, "create")
        inv = get_object_or_404(StaffInvitation, id=invite_id)
        if inv.status == InvitationStatus.ACCEPTED:
            raise ValidationError({"detail": "This invite was already accepted."})
        inv.token = secrets.token_urlsafe(32)
        inv.status = InvitationStatus.INVITED
        inv.expires_at = timezone.now() + timezone.timedelta(hours=72)
        inv.save(update_fields=["token", "status", "expires_at", "updated_at"])
        link = staff_link(f"/invite/{inv.token}")
        from apps.common import emails
        from apps.common.mailer import send_branded
        send_branded(inv.email, emails.staff_invite(
            getattr(inv.invited_by, "full_name", "") or getattr(inv.invited_by, "email", "") if inv.invited_by_id else request.user.full_name,
            inv.role.name if inv.role_id else None, link), tags={"type": "staff_invite"})
        _audit(request, "staff_invite_resent", target_type="invite", target_id=inv.id,
               ref=inv.email)
        return Response({"id": str(inv.id), "status": inv.status, "expires_at": inv.expires_at})

    @extend_schema(tags=["Auth · Staff"], summary="Cancel an invite", responses=OpenApiTypes.OBJECT)
    def delete(self, request, invite_id):
        _require(request.user, "edit")
        inv = get_object_or_404(StaffInvitation, id=invite_id)
        if inv.status == InvitationStatus.ACCEPTED:
            raise ValidationError({"detail": "This invite was already accepted."})
        inv.status = InvitationStatus.EXPIRED
        inv.expires_at = timezone.now()
        inv.save(update_fields=["status", "expires_at", "updated_at"])
        _audit(request, "staff_invite_cancelled", target_type="invite", target_id=inv.id,
               ref=inv.email)
        return Response(status=204)


def _guard_target(request, user):
    """Signing out an Owner's or money role's sessions takes an Owner."""
    if user.role_id and (user.role.can_move_money or user.role.name == "Owner") \
            and user.id != request.user.id and not _is_owner(request.user):
        raise PermissionDenied("Only an Owner can sign out this person's sessions.")


class StaffUserSessionsView(APIView):
    """GET a staff member's active sessions; POST .../revoke-all/ signs them out
    everywhere. settings_admin view / edit."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Auth · Staff"], summary="A staff member's active sessions", responses=OpenApiTypes.OBJECT)
    def get(self, request, staff_id):
        from .views_auth import _session_payload
        _require(request.user, "view")
        user = get_object_or_404(StaffUser, id=staff_id)
        active = StaffSession.objects.filter(staff=user, revoked_at__isnull=True,
                                             expires_at__gt=timezone.now()) \
            .order_by("-last_active_at")
        return Response(_session_payload(active, getattr(request, "auth_session", None)))

    @extend_schema(tags=["Auth · Staff"], summary="Sign a staff member out everywhere",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, staff_id):
        _require(request.user, "edit")
        user = get_object_or_404(StaffUser, id=staff_id)
        _guard_target(request, user)
        qs = StaffSession.objects.filter(staff=user, revoked_at__isnull=True)
        current = getattr(request, "auth_session", None)
        if current is not None:
            qs = qs.exclude(id=current.id)          # never your own current session
        n = qs.update(revoked_at=timezone.now())
        _audit(request, "staff_sessions_revoked", target_type="staff", target_id=user.id,
               ref=user.email, count=n)
        return Response({"revoked": n})


class StaffUserSessionDetailView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Auth · Staff"], summary="Terminate one of a staff member's sessions", responses=OpenApiTypes.OBJECT)
    def delete(self, request, staff_id, session_id):
        _require(request.user, "edit")
        user = get_object_or_404(StaffUser, id=staff_id)
        _guard_target(request, user)
        sess = get_object_or_404(StaffSession, id=session_id, staff=user,
                                 revoked_at__isnull=True)
        sess.revoked_at = timezone.now()
        sess.save(update_fields=["revoked_at", "updated_at"])
        _audit(request, "staff_session_revoked", target_type="staff", target_id=user.id,
               ref=user.email, session=str(sess.id), device_ip=sess.ip,
               location=sess.location)
        return Response(status=204)
