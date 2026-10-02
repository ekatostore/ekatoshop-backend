"""The bell: ops/me/alerts/…  Always scoped to the caller; areas re-checked at read."""
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import CursorPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import IsStaff, has_area_permission

from .models import StaffAlert
from .staff_alerts import KINDS


class StaffAlertSerializer(serializers.ModelSerializer):
    unread = serializers.SerializerMethodField()

    class Meta:
        model = StaffAlert
        fields = ["id", "kind", "area", "tone", "title", "body", "target_type", "target_id",
                  "target_ref", "created_at", "read_at", "unread"]

    def get_unread(self, obj) -> bool:
        return obj.read_at is None


class _Cursor(CursorPagination):
    ordering = ("-created_at", "-id")
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 50


def my_alerts(user):
    """The caller's alerts, limited to areas their role can view *now*."""
    areas = {a for a, _ in KINDS.values() if a}
    visible = [a for a in areas if has_area_permission(user, a, "view")]
    return StaffAlert.objects.filter(recipient=user, area__in=visible + [""])


class _Base(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]


class AlertListView(_Base):
    @extend_schema(tags=["My account"], summary="My alerts (the bell)",
                   responses={200: StaffAlertSerializer(many=True)})
    def get(self, request):
        qs = my_alerts(request.user)
        if request.query_params.get("unread") in ("true", "1"):
            qs = qs.filter(read_at__isnull=True)
        pager = _Cursor()
        page = pager.paginate_queryset(qs, request, view=self)
        return pager.get_paginated_response(StaffAlertSerializer(page, many=True).data)


class AlertSummaryView(_Base):
    @extend_schema(tags=["My account"], summary="Unread count for the bell (poll this)", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        qs = my_alerts(request.user).filter(read_at__isnull=True)
        latest = qs.order_by("-created_at").values_list("created_at", flat=True).first()
        return Response({"unread": qs.count(), "latest_at": latest})


class AlertReadView(_Base):
    @extend_schema(tags=["My account"], summary="Mark one alert read", request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, alert_id):
        alert = get_object_or_404(StaffAlert, id=alert_id, recipient=request.user)
        if alert.read_at is None:
            alert.read_at = timezone.now()
            alert.save(update_fields=["read_at"])
        return Response(status=204)


class AlertReadAllView(_Base):
    @extend_schema(tags=["My account"], summary="Mark everything up to `before` read", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        raw = (request.data or {}).get("before")
        before = parse_datetime(raw) if raw else None
        if raw and before is None:
            raise ValidationError({"before": ["Use an ISO datetime."]})
        qs = my_alerts(request.user).filter(read_at__isnull=True)
        if before is not None:
            if timezone.is_naive(before):
                before = timezone.make_aware(before)
            qs = qs.filter(created_at__lte=before)
        return Response({"marked": qs.update(read_at=timezone.now())})
