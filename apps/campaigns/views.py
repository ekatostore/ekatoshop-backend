"""
Campaign admin API (staff, `campaigns` area) + public shop read API.

Lifecycle changes go through guarded service actions, never raw status writes.
The public shop serializer never exposes cost/supplier/FX/margin internals.
"""
import re

import django_filters
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import generics, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.common.negotiation import FileDownloadNegotiation
from apps.accounts.auth import CustomerTokenAuthentication, StaffTokenAuthentication
from apps.accounts.permissions import IsStaff, RoleAreaPermission, has_area_permission
from apps.catalog.models import Category
from apps.common.errors import api_error
from apps.common.responses import CampaignFacetsResponse, ErrorResponse

from . import services
from .enums import CampaignStatus
from .models import Campaign, CampaignImage, CampaignTier, FxRate
from .serializers import (
    AudienceRowSerializer,
    CampaignAdminSerializer,
    CampaignCreateSerializer,
    CampaignImageSerializer,
    CampaignStatsResponse,
    CampaignSummaryResponse,
    CampaignTierSerializer,
    CancelCampaignSerializer,
    CustomerCampaignSerializer,
    ExtendDeadlineSerializer,
    FxRateSerializer,
    NudgeRequestSerializer,
    NudgeResponse,
    NudgeTestResponse,
    NudgeTestSerializer,
    PublishRequestSerializer,
)

CAMPAIGNS = "campaigns"


class _StaffViewSet(viewsets.ModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]


class FxRateViewSet(_StaffViewSet):
    """Reads are open to every staff role (PO totals need the rate); writes need
    settings_admin."""
    required_area = "settings_admin"
    queryset = FxRate.objects.all()
    serializer_class = FxRateSerializer
    ordering_fields = ["date", "created_at"]

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsStaff()]
        return super().get_permissions()


class CampaignAdminFilter(django_filters.FilterSet):
    status__in = django_filters.BaseInFilter(field_name="status", lookup_expr="in")
    ready_for_po = django_filters.BooleanFilter(
        method="filter_ready_for_po",
        help_text="true = MOQ reached (or target_met), paid units, and no PO issued yet.")

    class Meta:
        model = Campaign
        fields = ["status", "status__in", "category", "supplier", "product", "ready_for_po",
                  "refund_pending"]

    refund_pending = django_filters.BooleanFilter(
        method="filter_refund_pending",
        help_text="true = deadline passed below MOQ; buyers' money still held, waiting "
                  "for Finance to run fail-and-refund.")

    def filter_refund_pending(self, qs, name, value):
        if value is None:
            return qs
        pending = Q(status=CampaignStatus.CLOSING, closed_at__isnull=False,
                    committed_units__lt=F("moq_target"))
        return qs.filter(pending) if value else qs.exclude(pending)

    def filter_ready_for_po(self, qs, name, value):
        if value is None:
            return qs
        from apps.fulfillment.models import PurchaseOrder
        has_po = Exists(PurchaseOrder.objects.filter(campaign=OuterRef("pk")))
        reached = (Q(status=CampaignStatus.TARGET_MET)
                   | Q(status__in=[CampaignStatus.LIVE, CampaignStatus.CLOSING],
                       moq_target__gt=0, committed_units__gte=F("moq_target")))
        ready = reached & Q(committed_units__gt=0) & ~Q(has_po)
        return qs.filter(ready) if value else qs.exclude(ready)


_ORDER_PARAMS = ["deadline", "created_at", "committed_units", "progress"]
# "progress" is exposed to clients but sorts on the progress_ratio annotation.
_ADMIN_ORDERING = ["deadline", "created_at", "committed_units",
                   ("progress_ratio", "progress")]


@extend_schema_view(list=extend_schema(parameters=[OpenApiParameter(
    "ordering", OpenApiTypes.STR, OpenApiParameter.QUERY,
    description="Sort field; prefix '-' for descending. Default: -created_at.",
    enum=[o for f in _ORDER_PARAMS for o in (f, f"-{f}")])]))
class CampaignViewSet(_StaffViewSet):
    required_area = CAMPAIGNS
    queryset = Campaign.objects.select_related(
        "product", "supplier", "category", "fx_rate").prefetch_related("tiers", "images").all()
    serializer_class = CampaignAdminSerializer
    filterset_class = CampaignAdminFilter
    search_fields = ["code", "title", "product__title", "product__sku_code"]
    ordering_fields = _ADMIN_ORDERING
    ordering = ["-created_at", "id"]

    def get_queryset(self):
        return services.annotate_campaign_metrics(super().get_queryset())

    @extend_schema(tags=["Campaigns"], summary="Facet counts for the campaign list",
                   responses={200: CampaignFacetsResponse})
    @action(detail=False, methods=["get"])
    def facets(self, request):
        base = Campaign.objects.all()
        status_counts = dict(
            base.values_list("status").annotate(n=Count("id")))
        category = [{"id": r["category"], "name": r["category__name"], "count": r["n"]}
                    for r in base.values("category", "category__name")
                    .annotate(n=Count("id")).order_by("-n")]
        supplier = [{"id": r["supplier"], "name": r["supplier__company_name"],
                     "count": r["n"]}
                    for r in base.values("supplier", "supplier__company_name")
                    .annotate(n=Count("id")).order_by("-n")]
        return Response({"status": status_counts, "category": category,
                         "supplier": supplier})

    def perform_create(self, serializer):
        for _ in range(3):  # tolerate a rare code collision
            try:
                serializer.save(created_by=self.request.user,
                                code=services.generate_campaign_code())
                return
            except IntegrityError:
                continue
        raise ValidationError({"code": "Could not allocate a campaign code; retry."})

    def _require(self, action_name):
        if not has_area_permission(self.request.user, CAMPAIGNS, action_name):
            raise PermissionDenied(f"You lack '{action_name}' on campaigns.")

    @extend_schema(tags=["Campaigns"], summary="Publish a campaign (draft -> live)",
                   request=PublishRequestSerializer,
                   responses={200: CampaignAdminSerializer})
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        self._require("approve")  # publishing is an approval-level action
        ser = PublishRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        campaign = services.publish(self.get_object(), request.user)
        notify = ser.validated_data.get("notify")
        if notify:
            campaign._broadcast = services.launch_broadcast(
                campaign, notify, actor=request.user)
        return Response(self.get_serializer(campaign).data)

    @extend_schema(tags=["Campaigns"], summary="Extend a live campaign deadline",
                   request=ExtendDeadlineSerializer,
                   responses={200: CampaignAdminSerializer})
    @action(detail=True, methods=["post"], url_path="extend-deadline")
    def extend_deadline(self, request, pk=None):
        self._require("edit")
        ser = ExtendDeadlineSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        campaign = services.extend_deadline(
            self.get_object(), ser.validated_data["new_deadline"], request.user,
            notify_buyers=ser.validated_data["notify_buyers"])
        return Response(self.get_serializer(campaign).data)

    @extend_schema(tags=["Campaigns"], summary="Cancel a campaign",
                   request=CancelCampaignSerializer,
                   responses={200: CampaignAdminSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        self._require("edit")
        ser = CancelCampaignSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        campaign = services.cancel(self.get_object(), request.user,
                                   reason=ser.validated_data["reason"])
        return Response(self.get_serializer(campaign).data)


    @extend_schema(tags=["Campaigns"], summary="Dashboard summary counts",
                   responses={200: CampaignSummaryResponse})
    @action(detail=False, methods=["get"])
    def summary(self, request):
        fin = has_area_permission(request.user, "ledger_finance", "view")
        return Response(services.dashboard_summary(include_finance=fin))

    @extend_schema(tags=["Campaigns"], summary="Per-campaign live stats",
                   responses={200: CampaignStatsResponse})
    @action(detail=True, methods=["get"])
    def stats(self, request, pk=None):
        return Response(services.campaign_stats(self.get_object()))

    @extend_schema(
        tags=["Campaigns"], summary="Nudge committed buyers",
        request=NudgeRequestSerializer,
        parameters=[OpenApiParameter(
            "Idempotency-Key", OpenApiTypes.STR, OpenApiParameter.HEADER, required=False,
            description="Replays are de-duplicated; safe against double-clicks.")],
        responses={200: NudgeResponse, 429: ErrorResponse})
    @action(detail=True, methods=["post"])
    def nudge(self, request, pk=None):
        self._require_nudge()
        ser = NudgeRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        key = request.headers.get("Idempotency-Key") or None
        try:
            result = services.nudge_participants(
                self.get_object(), d["channels"], request.user,
                idempotency_key=key, body=d.get("body"),
                customer_ids=d.get("customer_ids") or None, send_at=d.get("send_at"),
                audience=d.get("audience", "participants"))
        except ValidationError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            if detail.get("code") == "nudge_cooldown":
                return api_error("nudge_cooldown", detail.get("detail", "Try later."), 429)
            raise
        return Response(result)

    def _require_nudge(self):
        if not (has_area_permission(self.request.user, CAMPAIGNS, "approve")
                or has_area_permission(self.request.user, "messaging", "create")):
            raise PermissionDenied("Nudging needs campaigns:approve or messaging:create.")

    @extend_schema(tags=["Campaigns"], summary="Send a test nudge to yourself",
                   description="Sends the draft to the signed-in staff member's own 2FA "
                               "phone (sms/whatsapp) or email. Not subject to the "
                               "6-hour nudge cooldown; nothing is logged to customers.",
                   request=NudgeTestSerializer, responses={200: NudgeTestResponse})
    @action(detail=True, methods=["post"], url_path="nudge/test")
    def nudge_test(self, request, pk=None):
        self._require_nudge()
        ser = NudgeTestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(services.nudge_test(
            self.get_object(), channel=ser.validated_data["channel"],
            body=ser.validated_data["body"], staff=request.user))

    @extend_schema(tags=["Campaigns"], summary="Nudge audiences with sizes",
                   responses={200: AudienceRowSerializer(many=True)})
    @action(detail=True, methods=["get"])
    def audiences(self, request, pk=None):
        return Response(services.audience_rows(self.get_object()))

    @extend_schema(tags=["Campaigns"], summary="How many campaigns wait in MOQ actions (the sidebar badge)",
                   responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"], url_path="moq-queue/count")
    def moq_queue_count(self, request):
        return Response({"count": services.moq_queue_count()})

    @extend_schema(tags=["Campaigns"], summary="Download a campaign flier (PNG)",
                   responses={200: OpenApiResponse(OpenApiTypes.BINARY,
                                                   description="image/png flier")})
    @action(detail=True, methods=["get"], content_negotiation_class=FileDownloadNegotiation)
    def flier(self, request, pk=None):
        png = services.render_flier_png(self.get_object())
        resp = HttpResponse(png, content_type="image/png")
        campaign = self.get_object()
        resp["Content-Disposition"] = f'inline; filename="{campaign.code}-flier.png"'
        return resp

    @extend_schema(tags=["Campaigns"], summary="Create a campaign (nested tiers + images)",
                   request=CampaignCreateSerializer, responses={201: CampaignAdminSerializer})
    def create(self, request, *args, **kwargs):
        ser = CampaignCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        tiers = data.pop("tiers", [])
        image_urls = data.pop("image_urls", [])
        source_request = data.pop("source_request", None)
        with transaction.atomic():
            campaign = None
            for _ in range(3):  # tolerate a rare code collision
                try:
                    campaign = Campaign.objects.create(
                        created_by=request.user,
                        code=services.generate_campaign_code(), **data)
                    break
                except IntegrityError:
                    continue
            if campaign is None:
                raise ValidationError({"code": "Could not allocate a campaign code; retry."})
            for t in tiers:
                CampaignTier.objects.create(campaign=campaign, **t)
            for i, url in enumerate(image_urls):
                CampaignImage.objects.create(campaign=campaign, url=url, sort_order=i)
            if source_request:
                from apps.engagement.requests import link_campaign
                link_campaign(source_request, campaign)
        campaign = self.get_queryset().get(pk=campaign.pk)
        return Response(CampaignAdminSerializer(campaign).data, status=201)


class CampaignTierViewSet(_StaffViewSet):
    required_area = CAMPAIGNS
    queryset = CampaignTier.objects.select_related("campaign").all()
    serializer_class = CampaignTierSerializer
    filterset_fields = ["campaign", "is_active"]

    @staticmethod
    def _guard(campaign):
        if not campaign.is_structurally_editable:
            raise ValidationError(
                {"campaign": "Tiers are frozen after publish / once locked."})

    def perform_create(self, serializer):
        self._guard(serializer.validated_data["campaign"])
        serializer.save()

    def perform_update(self, serializer):
        self._guard(serializer.instance.campaign)
        serializer.save()

    def perform_destroy(self, instance):
        self._guard(instance.campaign)
        instance.delete()


class CampaignImageViewSet(_StaffViewSet):
    required_area = CAMPAIGNS
    queryset = CampaignImage.objects.select_related("campaign").all()
    serializer_class = CampaignImageSerializer
    filterset_fields = ["campaign"]


# --- Public shop (read-only, customer-safe) ------------------------------
VISIBLE = [CampaignStatus.LIVE, CampaignStatus.CLOSING, CampaignStatus.TARGET_MET]


class ShopCampaignFilter(django_filters.FilterSet):
    # public contract: customers can only ever ask for visible statuses
    status = django_filters.ChoiceFilter(
        choices=[(s.value, s.label) for s in VISIBLE])

    class Meta:
        model = Campaign
        fields = ["category", "status"]


SHOP_REF = re.compile(r"[A-Za-z0-9-]{3,32}")

SHOP_ORDERING = ["deadline", "committed_units", "created_at"]


@extend_schema_view(list=extend_schema(parameters=[OpenApiParameter(
    "ordering", OpenApiTypes.STR, OpenApiParameter.QUERY,
    description="Sort field; prefix with '-' for descending. Default: -created_at.",
    enum=[o for f in SHOP_ORDERING for o in (f, f"-{f}")])]))
class ShopCampaignViewSet(viewsets.ReadOnlyModelViewSet):
    """Public storefront campaigns. Filters: category (includes subcategories),
    status, status_group (near_moq | closing_24h | target_met | just_launched),
    price_min / price_max (current tier), delivery_within_days, search,
    include_closed (failed in the last 30 days). ordering: closest_to_moq,
    relevance, deadline, committed_units, created_at, current_price, published_at."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [AllowAny]
    serializer_class = CustomerCampaignSerializer
    filter_backends = []

    def get_queryset(self):
        from . import shop
        params = self.request.query_params
        shop.validate_params(params)
        # Smarter search: if nothing matches, retry with typos fixed (and say so).
        params, self._search_corrected = shop.resolve_search(params)
        qs = shop.apply_filters(shop.base_queryset(params), params)
        return shop.apply_ordering(qs, params)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        if isinstance(response.data, dict):
            response.data["search_corrected"] = getattr(self, "_search_corrected", None)
        return response

    def get_serializer_context(self):
        from apps.accounts.models import Customer
        ctx = super().get_serializer_context()
        user = getattr(self.request, "user", None)
        ctx["customer"] = user if isinstance(user, Customer) else None
        ctx["detail"] = self.action == "retrieve"
        return ctx

    def finalize_response(self, request, response, *args, **kwargs):
        from django.utils.cache import patch_cache_control
        response = super().finalize_response(request, response, *args, **kwargs)
        if request.method == "GET" and response.status_code == 200:
            patch_cache_control(response, max_age=15, public=True)
        return response

    @extend_schema(tags=["Shop"], summary="Facet counts for browse / search")
    @action(detail=False, methods=["get"])
    def facets(self, request):
        from . import shop
        shop.validate_params(request.query_params)
        params, _ = shop.resolve_search(request.query_params)   # counts match the results
        return Response(shop.facets(params))

    @extend_schema(tags=["Shop"], summary="Buyers tab")
    @action(detail=True, methods=["get"])
    def buyers(self, request, pk=None):
        from . import shop
        return Response(shop.buyers(self.get_object()))

    @extend_schema(tags=["Shop"], summary="Share flier (PNG) - the QR carries the sharer's ?ref= code",
                   parameters=[OpenApiParameter("ref", OpenApiTypes.STR, OpenApiParameter.QUERY,
                                                description="The sharer's referral code (A-Z, 0-9, -; 3-32).")],
                   responses={(200, "image/png"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], content_negotiation_class=FileDownloadNegotiation)
    def flier(self, request, pk=None):
        """A visible campaign's share flier. Only a well-formed referral code goes
        into the QR link; anything else is ignored (no arbitrary text in a flier)."""
        campaign = self.get_object()
        ref = (request.query_params.get("ref") or "").strip()
        link = services.share_url(campaign)
        if SHOP_REF.fullmatch(ref):
            link = f"{link}?ref={ref.upper()}"
        resp = HttpResponse(services.render_flier_png(campaign, link=link), content_type="image/png")
        resp["Content-Disposition"] = f'inline; filename="ekatostore-{campaign.code}-flier.png"'
        resp["Cache-Control"] = "public, max-age=300"
        return resp

    @extend_schema(tags=["Shop · Campaigns"], summary="Live activity: units, joins in the last hour, last join",
                   responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def pulse(self, request, pk=None):
        """Polled by open campaign pages (every 30 s; slower in lite mode). Cached
        15 s per campaign, so a crowd of viewers costs one query per 15 s."""
        from datetime import timedelta

        from django.core.cache import cache
        from django.utils import timezone

        from apps.orders.models import Payment
        campaign = self.get_object()
        key = f"shop:pulse:{campaign.id}"
        data = cache.get(key)
        if data is None:
            paid = Payment.objects.filter(order__campaign=campaign, status="succeeded", paid_at__isnull=False)
            last = paid.order_by("-paid_at").values_list("paid_at", flat=True).first()
            data = {
                "committed_units": campaign.committed_units,
                "moq_target": campaign.moq_target,
                "status": campaign.status,
                "joins_last_hour": (paid.filter(paid_at__gte=timezone.now() - timedelta(hours=1))
                                    .values("order_id").distinct().count()),
                "last_join_at": last.isoformat() if last else None,
            }
            cache.set(key, data, 15)
        return Response(data)

    @extend_schema(tags=["Shop · Campaigns"], summary="Verified reviews of this product (all its group buys)",
                   parameters=[OpenApiParameter("limit", int), OpenApiParameter("offset", int)],
                   responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def reviews(self, request, pk=None):
        from apps.engagement import reviews as rv
        from apps.engagement.models import ProductReview
        campaign = self.get_object()
        try:
            limit = max(1, min(50, int(request.query_params.get("limit", 10))))
            offset = max(0, int(request.query_params.get("offset", 0)))
        except ValueError:
            limit, offset = 10, 0
        qs = (ProductReview.objects.filter(product_id=campaign.product_id, status="published")
              .select_related("customer", "campaign").order_by("-created_at"))
        return Response({"summary": rv.summary(campaign.product_id),
                         "results": [rv.public_review(r) for r in qs[offset:offset + limit]],
                         "next_offset": offset + limit if qs.count() > offset + limit else None})



@extend_schema_view(get=extend_schema(
    tags=["Shop"], summary="Resolve a visible campaign by its short code",
    responses={200: CustomerCampaignSerializer}))
class ShopCampaignByCodeView(generics.RetrieveAPIView):
    """Short-link resolver: look a campaign up by its human `code` (the prefix
    of the /c/{code}-{slug} share link) instead of its UUID."""
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CustomerCampaignSerializer
    lookup_field = "code"
    lookup_url_kwarg = "code"

    def get_queryset(self):
        from . import shop
        return shop.base_queryset({})

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "detail": True}


class ShopCategorySerializer(serializers.ModelSerializer):
    campaign_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Category
        fields = ["id", "name", "slug", "description", "parent", "sort_order", "image_url", "campaign_count"]


@extend_schema_view(get=extend_schema(
    tags=["Shop"], summary="Public category browse (only categories with live campaigns)"))
class ShopCategoryView(generics.ListAPIView):
    """Flat list of categories that currently have at least one visible campaign,
    each with its live-campaign count. Feeds the storefront's category filter
    (`GET /shop/campaigns/?category=<id>`)."""
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = ShopCategorySerializer
    pagination_class = None

    def get_queryset(self):
        return (Category.objects
                .annotate(campaign_count=Count(
                    "campaigns", filter=Q(campaigns__status__in=VISIBLE)))
                .filter(campaign_count__gt=0, is_visible=True)
                .order_by("sort_order", "name"))


class _CategoryLinkSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    slug = serializers.CharField()


class _CategoryChildSerializer(_CategoryLinkSerializer):
    campaign_count = serializers.IntegerField()


class ShopCategoryDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    slug = serializers.CharField()
    description = serializers.CharField()
    image_url = serializers.CharField()
    campaign_count = serializers.IntegerField(help_text="Open group buys here, subcategories included.")
    parent = _CategoryLinkSerializer(allow_null=True)
    children = _CategoryChildSerializer(many=True)


@extend_schema(tags=["Shop"], summary="One category page, by slug (works even with nothing open)",
               responses=ShopCategoryDetailSerializer)
class ShopCategoryDetailView(generics.GenericAPIView):
    """GET /shop/categories/<slug>/ - a visible category for /categories/<slug>: its
    intro, how many group buys are open (subcategories included), its parent and its
    subcategories, for breadcrumbs and links. Its campaigns come from
    /shop/campaigns/?category=<id>."""
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = ShopCategoryDetailSerializer

    def get(self, request, slug):
        from . import shop   # local, like the other shop views (avoids an import cycle)
        cat = generics.get_object_or_404(Category.objects.select_related("parent"), slug=slug, is_visible=True)

        def open_count(category_id):
            return Campaign.objects.filter(category_id__in=shop.descendant_ids(category_id), status__in=VISIBLE).count()

        children = [
            {"id": ch.id, "name": ch.name, "slug": ch.slug, "campaign_count": open_count(ch.id)}
            for ch in Category.objects.filter(parent=cat, is_visible=True).order_by("sort_order", "name")
        ]
        parent = cat.parent if cat.parent_id and cat.parent.is_visible else None
        return Response(ShopCategoryDetailSerializer({
            "id": cat.id, "name": cat.name, "slug": cat.slug, "description": cat.description,
            "image_url": cat.image_url, "campaign_count": open_count(cat.id),
            "parent": {"id": parent.id, "name": parent.name, "slug": parent.slug} if parent else None,
            "children": children,
        }).data)
