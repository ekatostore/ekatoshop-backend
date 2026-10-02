"""
Catalog & supplier admin API (staff only).

RBAC via the Phase-1 area matrix:
  - Product / ProductMedia / Category / Supplier -> "campaigns" area
    (Ops manages the catalog it builds campaigns from).
  - DutyClass -> "settings_admin" (tax configuration; Owner-level), since duty
    rates directly move landed cost and margins.
GET->view, POST->create, PUT/PATCH->edit, DELETE->edit, all enforced
server-side and deny-by-default. Products and Suppliers soft-delete.
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import IsStaff, RoleAreaPermission, has_area_permission

from .models import Category, DutyClass, Product, ProductMedia, Supplier
from .serializers import (
    CategoryReorderSerializer,
    ProductBulkImportSerializer,
    CategorySerializer,
    DutyClassSerializer,
    ProductMediaSerializer,
    ProductSerializer,
    SupplierSerializer,
)


class _StaffViewSet(viewsets.ModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]


class _SoftDeleteMixin:
    """Deactivate instead of destroying, preserving history and FKs."""

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        obj.is_active = False
        obj.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class DutyClassViewSet(_StaffViewSet):
    def perform_update(self, serializer):
        old = serializer.instance.duty_rate
        obj = serializer.save()
        if obj.duty_rate != old:
            from .services import reprice_margins_for_duty_change
            reprice_margins_for_duty_change(obj, old, actor=self.request.user)

    @extend_schema(summary="Landed-cost example for this class (?cif=1000)")
    @action(detail=True, methods=["get"], url_path="landed-example")
    def landed_example(self, request, pk=None):
        from decimal import Decimal, InvalidOperation

        from rest_framework.exceptions import ValidationError

        from .services import landed_example
        try:
            cif = Decimal(request.query_params.get("cif", "1000"))
        except InvalidOperation as exc:
            raise ValidationError({"cif": ["Must be a number."]}) from exc
        return Response(landed_example(self.get_object(), cif))

    required_area = "settings_admin"
    queryset = DutyClass.objects.all()
    serializer_class = DutyClassSerializer
    search_fields = ["name", "applies_to"]
    ordering_fields = ["name", "duty_rate", "created_at"]


LIVE = ["live", "closing"]


class CategoryViewSet(_StaffViewSet):
    required_area = "campaigns"
    serializer_class = CategorySerializer
    filterset_fields = ["parent", "duty_class", "is_visible"]
    search_fields = ["name"]
    ordering_fields = ["sort_order", "name", "created_at"]

    def get_queryset(self):
        from django.db.models import Count, IntegerField, OuterRef, Subquery
        from django.db.models.functions import Coalesce

        from apps.campaigns.models import Campaign
        products = (Product.objects.filter(category=OuterRef("pk")).order_by()
                    .values("category").annotate(n=Count("id")).values("n"))
        live = (Campaign.objects.filter(category=OuterRef("pk"), status__in=LIVE).order_by()
                .values("category").annotate(n=Count("id")).values("n"))
        return (Category.objects.select_related("duty_class", "parent__duty_class",
                                                "parent__parent__duty_class")
                .annotate(product_count=Coalesce(Subquery(products,
                                                          output_field=IntegerField()), 0),
                          live_campaign_count=Coalesce(Subquery(live,
                                                                output_field=IntegerField()), 0)))

    def destroy(self, request, *args, **kwargs):
        from apps.campaigns.models import Campaign
        cat = self.get_object()
        n_products = Product.objects.filter(category=cat).count()
        n_children = Category.objects.filter(parent=cat).count()
        n_campaigns = Campaign.objects.filter(category=cat).count()
        if n_products or n_children or n_campaigns:
            return Response({"code": "category_in_use",
                             "detail": "Move or delete its products, subcategories and "
                                       "campaigns first.",
                             "products": n_products, "subcategories": n_children,
                             "campaigns": n_campaigns}, status=409)
        return super().destroy(request, *args, **kwargs)

    @extend_schema(summary="Reorder / re-parent categories in one transaction",
                   request=CategoryReorderSerializer, responses={200: CategorySerializer(many=True)})
    @action(detail=False, methods=["post"])
    def reorder(self, request):
        from django.db import IntegrityError, transaction
        from rest_framework.exceptions import ValidationError
        ser = CategoryReorderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        rows = ser.validated_data["order"]
        ids = [r["id"] for r in rows]
        cats = {c.id: c for c in Category.objects.filter(id__in=ids)}
        missing = [str(i) for i in ids if i not in cats]
        if missing:
            raise ValidationError({"order": f"Unknown category id(s): {', '.join(missing[:5])}."})
        parent_of = {c.id: c.parent_id for c in Category.objects.all()}
        for r in rows:
            if "parent" in r:
                parent_of[r["id"]] = r["parent"]
        for cid in ids:            # no cycles after the move
            node, seen = parent_of.get(cid), {cid}
            while node is not None:
                if node in seen:
                    raise ValidationError({"order": "That order would nest a category inside "
                                                    "itself."})
                seen.add(node)
                node = parent_of.get(node)
        try:
            with transaction.atomic():
                for r in rows:
                    c = cats[r["id"]]
                    c.sort_order = r["sort_order"]
                    if "parent" in r:
                        c.parent_id = r["parent"]
                        if c.parent_id is None and c.duty_class_id is None:
                            raise ValidationError(
                                {"order": f"'{c.name}' needs a duty class to be top-level."})
                    c.save(update_fields=["sort_order", "parent", "updated_at"])
        except IntegrityError as exc:
            raise ValidationError({"order": "Two categories would share a name under the "
                                            "same parent."}) from exc
        return Response(CategorySerializer(self.get_queryset().filter(id__in=ids),
                                           many=True).data)


@extend_schema_view(list=extend_schema(parameters=[OpenApiParameter(
    "include_removed", bool, description="Also list removed (deactivated) suppliers. Off by default."),
]))
class SupplierViewSet(_SoftDeleteMixin, _StaffViewSet):
    required_area = "campaigns"
    queryset = Supplier.objects.prefetch_related("categories").all()
    serializer_class = SupplierSerializer
    filterset_fields = ["country", "is_active", "categories"]
    search_fields = ["company_name", "contact_person", "email"]
    ordering_fields = ["company_name", "on_time_rate", "created_at"]

    def get_queryset(self):
        """Lists and searches leave removed suppliers out, so no picker (new
        campaign, manual PO, search) offers them. Ops' Suppliers tab asks for
        them with ?include_removed=1; an explicit ?is_active= also wins. Opening
        one supplier (edit, restore) always works."""
        qs = super().get_queryset()
        params = self.request.query_params
        if (self.action == "list" and "is_active" not in params
                and params.get("include_removed", "").lower() not in ("1", "true")):
            qs = qs.filter(is_active=True)
        return qs

    def destroy(self, request, *args, **kwargs):
        """Remove (deactivate) a supplier - refused while it has open purchase
        orders, which would otherwise point at a supplier gone from Ops. Past
        orders and products keep it; it can be restored (PATCH is_active)."""
        from apps.common.errors import api_error
        from apps.fulfillment.enums import POStage
        from apps.fulfillment.models import PurchaseOrder
        from apps.platform.services import record_audit

        supplier = self.get_object()
        open_pos = PurchaseOrder.objects.filter(supplier=supplier).exclude(stage=POStage.RECEIVED).count()
        if open_pos:
            plural = "s" if open_pos != 1 else ""
            return api_error("supplier_has_open_pos",
                             f"{supplier.company_name} has {open_pos} open purchase order{plural}. "
                             "Receive or close them before removing this supplier.", 409, open_pos=open_pos)
        supplier.is_active = False
        supplier.save(update_fields=["is_active", "updated_at"])
        record_audit("supplier_removed", actor=request.user, target_type="supplier",
                     target_id=supplier.id, target_ref=supplier.company_name)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_update(self, serializer):
        was_active = serializer.instance.is_active
        supplier = serializer.save()
        if not was_active and supplier.is_active:
            from apps.platform.services import record_audit
            record_audit("supplier_restored", actor=self.request.user, target_type="supplier",
                         target_id=supplier.id, target_ref=supplier.company_name)


class ProductViewSet(_SoftDeleteMixin, _StaffViewSet):
    def get_queryset(self):
        from django.db.models import Count, IntegerField, OuterRef, Subquery
        from django.db.models.functions import Coalesce

        from apps.campaigns.models import Campaign
        allc = (Campaign.objects.filter(product=OuterRef("pk")).order_by().values("product")
                .annotate(n=Count("id")).values("n"))
        live = (Campaign.objects.filter(product=OuterRef("pk"), status__in=LIVE).order_by()
                .values("product").annotate(n=Count("id")).values("n"))
        return (super().get_queryset().select_related("default_supplier")
                .annotate(campaign_count=Coalesce(Subquery(allc, output_field=IntegerField()), 0),
                          live_campaign_count=Coalesce(Subquery(
                              live, output_field=IntegerField()), 0)))

    @extend_schema(summary="Bulk import products",
                   description="rows: product fields; `category` and `default_supplier` "
                               "accept a UUID or an exact name. Rows are saved "
                               "independently. update_existing=true updates rows whose "
                               "sku_code exists instead of failing them.",
                   request=ProductBulkImportSerializer)
    @action(detail=False, methods=["post"], url_path="bulk-import")
    def bulk_import(self, request):
        import uuid as _uuid

        from django.db import transaction
        if not has_area_permission(request.user, "campaigns", "create"):
            raise PermissionDenied("You lack 'create' on campaigns.")
        ser = ProductBulkImportSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        update = ser.validated_data["update_existing"]
        cats = {c.name.lower(): c.id for c in Category.objects.all()}
        sups = {s.company_name.lower(): s.id for s in Supplier.objects.all()}

        def resolve(value, names):
            if value in (None, ""):
                return value
            try:
                return str(_uuid.UUID(str(value)))
            except ValueError:
                found = names.get(str(value).strip().lower())
                return str(found) if found else value

        created, updated, failed = [], 0, []
        for i, raw in enumerate(ser.validated_data["rows"], start=1):
            row = dict(raw)
            row["category"] = resolve(row.get("category"), cats)
            if "default_supplier" in row:
                row["default_supplier"] = resolve(row.get("default_supplier"), sups)
            sku = str(row.get("sku_code") or "").strip()
            existing = Product.objects.filter(sku_code=sku).first() if sku else None
            if existing and not update:
                failed.append({"row": i, "sku": sku, "detail": "SKU already exists."})
                continue
            pser = ProductSerializer(existing, data=row, partial=bool(existing))
            if not pser.is_valid():
                failed.append({"row": i, "sku": sku, "detail": pser.errors})
                continue
            try:
                with transaction.atomic():
                    obj = pser.save()
            except Exception as exc:  # noqa: BLE001 - report the row, keep going
                failed.append({"row": i, "sku": sku, "detail": str(exc)[:200]})
                continue
            if existing:
                updated += 1
            else:
                created.append(str(obj.id))
        return Response({"created": len(created), "updated": updated,
                         "created_ids": created, "failed": failed},
                        status=201 if created else 200)

    required_area = "campaigns"
    queryset = Product.objects.select_related(
        "category", "default_supplier").prefetch_related("media").all()
    serializer_class = ProductSerializer
    filterset_fields = ["category", "default_supplier", "is_active"]
    search_fields = ["sku_code", "title"]
    ordering_fields = ["sku_code", "title", "created_at", "updated_at"]


class ProductMediaViewSet(_StaffViewSet):
    required_area = "campaigns"
    queryset = ProductMedia.objects.select_related("product").all()
    serializer_class = ProductMediaSerializer
    filterset_fields = ["product", "kind"]
    ordering_fields = ["sort_order", "created_at"]
