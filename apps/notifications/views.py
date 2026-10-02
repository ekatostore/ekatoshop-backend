"""
Notifications API. Template + translation management and the send-log are gated
by the `messaging` area; channel configuration is `settings_admin`. A manual
drain endpoint helps testing without a Celery worker. Customers read their own
send-log only.
"""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import serializers as drf  # noqa: F401
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import CustomerTokenAuthentication, StaffTokenAuthentication
from apps.accounts.permissions import (
    IsCustomer,
    IsStaff,
    RoleAreaPermission,
    has_area_permission,
)
from apps.common.responses import AudienceReach, DrainResponse

from . import engine
from .models import (
    MessageTemplate,
    MessageTemplateTranslation,
    Notification,
    NotificationChannelConfig,
)
from .serializers import (
    TemplatePreviewSerializer,
    TemplateTestSerializer,
    CustomerNotificationSerializer,
    MessageTemplateSerializer,
    NotificationChannelConfigSerializer,
    NotificationSerializer,
    TemplateTranslationSerializer,
)


class _StaffViewSet(viewsets.ModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]


class NotificationChannelConfigViewSet(_StaffViewSet):
    required_area = "settings_admin"
    queryset = NotificationChannelConfig.objects.all()
    serializer_class = NotificationChannelConfigSerializer


class MessageTemplateViewSet(_StaffViewSet):
    required_area = "messaging"
    serializer_class = MessageTemplateSerializer
    filterset_fields = ["state"]
    search_fields = ["key", "name"]

    def get_queryset(self):
        from datetime import timedelta

        from django.db.models import Count, IntegerField, OuterRef, Subquery
        from django.db.models.functions import Coalesce
        from django.utils import timezone
        since = timezone.now() - timedelta(days=30)
        sent = (Notification.objects.filter(template=OuterRef("pk"), status="sent",
                                            created_at__gte=since).order_by()
                .values("template").annotate(n=Count("id")).values("n"))
        return (MessageTemplate.objects.prefetch_related("translations")
                .annotate(sent_30d=Coalesce(Subquery(sent, output_field=IntegerField()), 0)))

    @extend_schema(tags=["Notifications"], summary="Send a test to yourself",
                   description="Renders with sample values and sends to your own 2FA phone "
                               "(sms / whatsapp) or email. Not logged to customers.",
                   request=TemplateTestSerializer)
    @action(detail=True, methods=["post"])
    def test(self, request, pk=None):
        from rest_framework.exceptions import ValidationError

        from . import providers
        ser = TemplateTestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        out = engine.render_template(self.get_object(), channel=d["channel"],
                                     language=d["language"], body=d["body"],
                                     subject=d["subject"])
        to = request.user.email if d["channel"] == "email" else request.user.phone_2fa
        if not to:
            raise ValidationError({"channel": "Add a 2FA phone (or email) to your account "
                                              "to receive tests."})
        ok, _pid = providers.send(d["channel"], to=to, subject=f"[TEST] {out['subject']}",
                                  body=f"[TEST] {out['body']}")
        return Response({"sent_to": to, "status": "sent" if ok else "failed", **out})

    @extend_schema(tags=["Notifications"], summary="Preview against a real order/customer",
                   description="Renders the saved body (or an unsaved draft) for one "
                               "channel with values from order_id / customer_id, else "
                               "samples. SMS results include segments, encoding and cost.",
                   request=TemplatePreviewSerializer)
    @action(detail=True, methods=["post"], permission_classes=[IsStaff])
    def preview(self, request, pk=None):
        from django.shortcuts import get_object_or_404
        from rest_framework.exceptions import PermissionDenied

        from apps.accounts.models import Customer
        from apps.accounts.permissions import has_area_permission
        from apps.orders.models import Order
        if not has_area_permission(request.user, "messaging", "view"):
            raise PermissionDenied("You lack 'view' on messaging.")
        ser = TemplatePreviewSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        order = (get_object_or_404(Order.objects.select_related("campaign", "customer"),
                                   id=d["order_id"]) if d.get("order_id") else None)
        customer = (get_object_or_404(Customer, id=d["customer_id"])
                    if d.get("customer_id") else None)
        ctx = engine.sample_context(order=order, customer=customer)
        return Response(engine.render_template(self.get_object(), channel=d["channel"],
                                               language=d["language"], body=d["body"],
                                               subject=d["subject"], ctx=ctx))


class PricingView(APIView):
    """Per-message costs for the template editor (messaging view)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Notifications"], summary="Message pricing", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from rest_framework.exceptions import PermissionDenied

        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(request.user, "messaging", "view"):
            raise PermissionDenied("You lack 'view' on messaging.")
        cfgs = {c.channel: c for c in NotificationChannelConfig.objects.all()}
        out = {ch: {"active": bool(c and c.is_active), "unit_cost_ghs": str(c.cost) if c else "0"}
               for ch, c in ((k, cfgs.get(k)) for k in ("sms", "push", "whatsapp", "email"))}
        out["sms"].update({"cost_per_segment": str(engine.sms_unit_cost(cfgs.get("sms"))),
                           "segment_chars": {"gsm7": [160, 153], "ucs2": [70, 67]}})
        return Response(out)


class TemplateTranslationViewSet(_StaffViewSet):
    required_area = "messaging"
    queryset = MessageTemplateTranslation.objects.all()
    serializer_class = TemplateTranslationSerializer
    filterset_fields = ["template", "language"]


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "messaging"
    serializer_class = NotificationSerializer
    queryset = Notification.objects.order_by("-created_at")
    filterset_fields = ["channel", "status", "recipient"]


@extend_schema_view(
    post=extend_schema(
        tags=["Notifications"], summary="Drain the outbox into notifications",
        request=None,
        responses={200: DrainResponse}),
)
class DrainOutboxView(APIView):
    """Manually drain the outbox (Celery does this on a schedule in prod)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "messaging"

    def post(self, request):
        processed = engine.drain_outbox()
        dispatched = engine.send_queued()
        return Response({"processed": processed, "dispatched": dispatched})


@extend_schema_view(
    get=extend_schema(
        tags=["Shop · Engagement"], summary="Customer's own notifications",
        request=None,
        responses={200: CustomerNotificationSerializer(many=True)}),
)
class CustomerNotificationsView(APIView):
    """GET shop/notifications/?category=orders|campaigns|refunds|account - the
    buyer's feed (one item per event), newest first, 25 per page."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="My notifications feed")
    def get(self, request):
        from rest_framework.pagination import PageNumberPagination

        from .models import FeedItem
        qs = FeedItem.objects.filter(customer=request.user)
        cat = request.query_params.get("category")
        if cat:
            qs = qs.filter(category=cat)
        pager = PageNumberPagination()
        page = pager.paginate_queryset(qs, request, view=self)
        return pager.get_paginated_response([_feed_row(f) for f in page])


def _feed_row(f):
    return {"id": str(f.id), "kind": f.kind, "category": f.category, "title": f.title,
            "body": f.body, "created_at": f.created_at, "read_at": f.read_at,
            "link": {"type": f.link_type, "id": str(f.link_id)} if f.link_type else None}


class CustomerFeedReadView(APIView):
    """POST shop/notifications/{id}/read/"""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Mark one notification read", request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, item_id):
        from django.shortcuts import get_object_or_404
        from django.utils import timezone

        from .models import FeedItem
        f = get_object_or_404(FeedItem, id=item_id, customer=request.user)
        if f.read_at is None:
            f.read_at = timezone.now()
            f.save(update_fields=["read_at"])
        return Response(status=204)


class NotificationPrefsView(APIView):
    """GET / PATCH shop/me/notification-prefs/ {moq_reached, shipping_updates,
    closing_soon, marketing_whatsapp}. Money, refund and security messages are
    always sent and aren't listed."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="My notification preferences", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from .feed import prefs
        return Response(prefs(request.user))

    @extend_schema(tags=["Shop · Account"], summary="Update my notification preferences", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def patch(self, request):
        from django.utils import timezone

        from .feed import PREF_KEYS, prefs
        c, d = request.user, request.data or {}
        bad = [k for k in d if k not in (*PREF_KEYS, "marketing_whatsapp")]
        if bad or any(not isinstance(v, bool) for v in d.values()):
            return Response({"detail": f"Booleans only for: {', '.join(PREF_KEYS)}, "
                                       f"marketing_whatsapp."}, status=400)
        saved = dict(c.notification_prefs or {})
        saved.update({k: v for k, v in d.items() if k in PREF_KEYS})
        c.notification_prefs = saved
        fields = ["notification_prefs"]
        if "marketing_whatsapp" in d and d["marketing_whatsapp"] != c.marketing_whatsapp_opt_in:
            c.marketing_whatsapp_opt_in = d["marketing_whatsapp"]
            c.marketing_opt_in_at = timezone.now()
            fields += ["marketing_whatsapp_opt_in", "marketing_opt_in_at"]
        c.save(update_fields=[*fields, "updated_at"])
        return Response(prefs(c))


class AudiencesView(APIView):
    """Reach preview per channel for a launch broadcast, optionally scoped to a
    category's buyers. Sizes are estimates from the customer base (real provider
    list membership isn't modelled). Used by the campaign create/publish flow."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(
        tags=["Notifications"], summary="Audience reach per channel",
        parameters=[OpenApiParameter("category", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     required=False)],
        responses={200: AudienceReach(many=True)})
    def get(self, request):
        if not (has_area_permission(request.user, "campaigns", "view")
                or has_area_permission(request.user, "messaging", "view")):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("Needs campaigns:view or messaging:view.")
        from apps.accounts.models import Customer
        from apps.campaigns.services import category_audience_ids
        category = request.query_params.get("category") or None
        ids = category_audience_ids(category) if category else None
        base = Customer.objects.filter(id__in=ids) if ids is not None else Customer.objects.all()
        n_all = base.count()
        n_email = base.exclude(email="").count()
        cat_name = ""
        if category:
            from apps.catalog.models import Category
            c = Category.objects.filter(id=category).first()
            cat_name = c.name if c else ""
        costs = {c.channel: str(c.cost) for c in
                 NotificationChannelConfig.objects.filter(is_active=True)}
        out = [
            {"channel": "whatsapp", "list_id": None,
             "name": f"{cat_name} list".strip() or "All customers", "size": n_all,
             "unit_cost_ghs": costs.get("whatsapp", "0")},
            {"channel": "push", "size": n_all, "unit_cost_ghs": costs.get("push", "0")},
            {"channel": "sms", "size": n_all, "unit_cost_ghs": str(engine.sms_unit_cost())},
            {"channel": "email", "size": n_email, "unit_cost_ghs": costs.get("email", "0")},
        ]
        return Response(out)



class CustomerNotificationsUnreadView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Unread notification count", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from .models import FeedItem
        return Response({"unread": FeedItem.objects.filter(customer=request.user,
                                                           read_at__isnull=True).count()})


class CustomerNotificationsReadAllView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="Mark my notifications read", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        from django.utils import timezone
        from .models import FeedItem
        n = FeedItem.objects.filter(customer=request.user, read_at__isnull=True) \
            .update(read_at=timezone.now())
        return Response({"marked": n})
