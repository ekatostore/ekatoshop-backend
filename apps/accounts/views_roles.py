"""Staff roles + their permission matrix - powers the invite selector and the
role editor (screen 35). Gated on settings_admin; note the money guard is role-
NAME based (Owner/Finance), so editing a role's permissions can never grant
money movement."""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field, extend_schema_view
from rest_framework import serializers, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .auth import StaffTokenAuthentication
from .enums import PermissionArea
from .models import Role, RolePermission
from .permissions import IsStaff, RoleAreaPermission

# tri-state level -> (can_view, can_create, can_edit, can_approve)
# "edit" grants view+create+edit; "approve" is never set via this editor - it is
# reserved for the seeded system roles (and money moves are role-name gated anyway).
_LEVEL_FLAGS = {
    "none": (False, False, False, False),
    "view": (True, False, False, False),
    "edit": (True, True, True, False),
}
_LEVELS = list(_LEVEL_FLAGS)


def _level(rp):
    if rp.can_create or rp.can_edit or rp.can_approve:
        return "edit"
    return "view" if rp.can_view else "none"


def _apply_permissions(role, perms):
    """Legacy { area: none|view|edit }. 'edit' keeps an existing approve flag
    (it used to wipe it, silently removing approvals from system roles)."""
    for area, level in perms.items():
        v, c, e, _a = _LEVEL_FLAGS[level]
        existing = RolePermission.objects.filter(role=role, area=area).first()
        a = bool(existing and existing.can_approve and level == "edit")
        _save_flags(role, area, v, c, e, a)


def _save_flags(role, area, v, c, e, a):
    from .permissions import money_policy_allows
    flags = {"view": v, "create": c, "edit": e, "approve": a}
    for act in list(flags):
        if flags[act] and not money_policy_allows(role, area, act):
            flags[act] = False      # money policy: stripped server-side
    if any(flags[k] for k in ("create", "edit", "approve")):
        flags["view"] = True        # can't act on what you can't see
    RolePermission.objects.update_or_create(
        role=role, area=area, defaults={f"can_{k}": v for k, v in flags.items()})


def _apply_matrix(role, matrix):
    rows = {rp.area: rp for rp in role.permissions.all()}
    for area, acts in matrix.items():
        cur = rows.get(area)
        get = lambda k: bool(acts.get(k, getattr(cur, f"can_{k}", False) if cur else False))  # noqa: E731
        _save_flags(role, area, get("view"), get("create"), get("edit"), get("approve"))


class RoleSerializer(serializers.ModelSerializer):
    """Read shape. `permissions` is { area: none|view|edit } for every area."""
    permissions = serializers.SerializerMethodField()
    permissions_matrix = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = ["id", "name", "description", "is_system", "can_move_money", "requires_2fa",
                  "member_count", "permissions", "permissions_matrix"]

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_permissions_matrix(self, role):
        rows = {rp.area: rp for rp in role.permissions.all()}
        return {area.value: {k: bool(rows[area.value] and getattr(rows[area.value], f"can_{k}"))
                             if area.value in rows else False
                             for k in ("view", "create", "edit", "approve")}
                for area in PermissionArea}

    @extend_schema_field(OpenApiTypes.INT)
    def get_member_count(self, role):
        return role.staff.filter(is_active=True).count() if hasattr(role, "staff") else 0

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_permissions(self, role):
        rows = {rp.area: rp for rp in role.permissions.all()}
        return {area.value: (_level(rows[area.value]) if area.value in rows else "none")
                for area in PermissionArea}


class RoleWriteSerializer(serializers.Serializer):
    """Create/update shape."""
    name = serializers.CharField(max_length=40, required=False)
    description = serializers.CharField(max_length=255, required=False, allow_blank=True)
    permissions = serializers.DictField(
        required=False,
        child=serializers.ChoiceField(choices=_LEVELS),
        help_text='{ "<area>": "none" | "view" | "edit" }. Areas: '
                  + ", ".join(a.value for a in PermissionArea))
    permissions_matrix = serializers.DictField(
        required=False, child=serializers.DictField(child=serializers.BooleanField()),
        help_text='{ "<area>": { "view", "create", "edit", "approve" } } - booleans; omitted '
                  'keys keep their current value. Wins over `permissions` when both are sent.')
    can_move_money = serializers.BooleanField(required=False)
    requires_2fa = serializers.BooleanField(required=False)

    def validate_permissions_matrix(self, value):
        valid = {a.value for a in PermissionArea}
        bad = set(value) - valid
        if bad:
            raise ValidationError(f"Unknown area(s): {', '.join(sorted(bad))}.")
        for area, acts in value.items():
            extra = set(acts) - {"view", "create", "edit", "approve"}
            if extra:
                raise ValidationError(f"{area}: unknown action(s) {', '.join(sorted(extra))}.")
        return value

    def validate_permissions(self, value):
        valid = {a.value for a in PermissionArea}
        bad = set(value) - valid
        if bad:
            raise ValidationError(f"Unknown area(s): {', '.join(sorted(bad))}.")
        return value


@extend_schema_view(
    list=extend_schema(tags=["Auth · Staff"], summary="List staff roles + permission matrix",
                       responses={200: RoleSerializer(many=True)}),
    retrieve=extend_schema(tags=["Auth · Staff"], summary="Get one role",
                           responses={200: RoleSerializer}),
    create=extend_schema(tags=["Auth · Staff"], summary="Create a custom role",
                         request=RoleWriteSerializer, responses={201: RoleSerializer}),
    update=extend_schema(tags=["Auth · Staff"], summary="Update a role's permissions",
                         request=RoleWriteSerializer, responses={200: RoleSerializer}),
    partial_update=extend_schema(tags=["Auth · Staff"], summary="Patch a role",
                                 request=RoleWriteSerializer, responses={200: RoleSerializer}),
)
class RoleViewSet(viewsets.ModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"
    serializer_class = RoleSerializer
    queryset = Role.objects.prefetch_related("permissions").order_by("name")
    http_method_names = ["get", "post", "put", "patch"]  # no delete

    def create(self, request, *args, **kwargs):
        ws = RoleWriteSerializer(data=request.data)
        ws.is_valid(raise_exception=True)
        if not ws.validated_data.get("name"):
            raise ValidationError({"name": "This field is required."})
        d = ws.validated_data
        self._check_money_flag(request, d)
        role = Role.objects.create(name=d["name"], description=d.get("description", ""),
                                   can_move_money=d.get("can_move_money", False),
                                   requires_2fa=d.get("requires_2fa", False))
        self._apply(role, d)
        self._audit(request, role, "role_created", d)
        return Response(RoleSerializer(role).data, status=201)

    @staticmethod
    def _check_money_flag(request, d):
        from .permissions import can_move_money
        if "can_move_money" in d and not (request.user.is_superuser
                                          or (can_move_money(request.user)
                                              and request.user.role_name == "Owner")):
            raise PermissionDenied("Only an Owner can change whether a role moves money.")

    @staticmethod
    def _apply(role, d):
        if "permissions_matrix" in d:
            _apply_matrix(role, d["permissions_matrix"])
        elif "permissions" in d:
            _apply_permissions(role, d["permissions"])
        if d.get("can_move_money") is False:     # re-apply the policy to existing rows
            _apply_matrix(role, {rp.area: {} for rp in role.permissions.all()})

    @staticmethod
    def _audit(request, role, action, d):
        from apps.platform.services import record_audit
        record_audit(action, actor=request.user, target_type="role", target_id=role.id,
                     target_ref=role.name,
                     metadata={k: v for k, v in d.items() if k != "description"})

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        role = self.get_object()
        ws = RoleWriteSerializer(data=request.data, partial=partial)
        ws.is_valid(raise_exception=True)
        data = ws.validated_data
        if "name" in data and data["name"] != role.name:
            if role.is_system:
                raise ValidationError({"name": "System roles cannot be renamed."})
            role.name = data["name"]
        if "description" in data:
            role.description = data["description"]
        self._check_money_flag(request, data)
        for flag in ("can_move_money", "requires_2fa"):
            if flag in data:
                setattr(role, flag, data[flag])
        role.save()
        self._apply(role, data)
        self._audit(request, role, "role_updated", data)
        role = Role.objects.prefetch_related("permissions").get(id=role.id)
        return Response(RoleSerializer(role).data)

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)
