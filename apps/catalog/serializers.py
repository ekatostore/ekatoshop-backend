from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import Category, DutyClass, Product, ProductMedia, Supplier


class DutyClassSerializer(serializers.ModelSerializer):
    live_campaigns = serializers.SerializerMethodField()

    class Meta:
        model = DutyClass
        fields = ["id", "name", "duty_rate", "hs_codes", "applies_to",
                  "included_in_landed_cost", "live_campaigns", "created_at", "updated_at"]

    @extend_schema_field(OpenApiTypes.INT)
    def get_live_campaigns(self, obj):
        cache = self.context.setdefault("_live_by_class", {})
        if "_built" not in cache:
            from .services import live_campaigns_by_duty_class
            cache.update(live_campaigns_by_duty_class())
            cache["_built"] = True
        return cache.get(obj.id, 0)
        read_only_fields = ["id", "created_at", "updated_at"]


class CategorySerializer(serializers.ModelSerializer):
    duty_class_name = serializers.CharField(source="duty_class.name", read_only=True,
                                            allow_null=True, default=None)
    duty_class_inherited = serializers.SerializerMethodField()
    effective_duty_class = serializers.SerializerMethodField()
    effective_duty_class_name = serializers.SerializerMethodField()
    effective_duty_rate = serializers.SerializerMethodField()
    product_count = serializers.IntegerField(read_only=True, default=0)
    live_campaign_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Category
        fields = ["id", "name", "slug", "description", "parent", "sort_order", "is_visible", "image_url",
                  "delivery_size",
                  "duty_class", "duty_class_name", "duty_class_inherited",
                  "effective_duty_class", "effective_duty_class_name", "effective_duty_rate",
                  "product_count", "live_campaign_count", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]
        # Left out, the slug is made from the name (and then kept, even on rename).
        extra_kwargs = {"slug": {"required": False}}

    def _eff(self, obj):
        from .models import effective_duty_class
        return effective_duty_class(obj)

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_duty_class_inherited(self, obj):
        return obj.duty_class_id is None and obj.parent_id is not None

    @extend_schema_field(OpenApiTypes.UUID)
    def get_effective_duty_class(self, obj):
        d = self._eff(obj)
        return str(d.id) if d else None

    @extend_schema_field(OpenApiTypes.STR)
    def get_effective_duty_class_name(self, obj):
        d = self._eff(obj)
        return d.name if d else None

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_effective_duty_rate(self, obj):
        d = self._eff(obj)
        return str(d.duty_rate) if d else None

    def validate(self, attrs):
        inst = self.instance
        parent = attrs.get("parent", getattr(inst, "parent", None))
        duty = attrs.get("duty_class", getattr(inst, "duty_class", None))
        if parent and inst and parent.id == inst.id:
            raise serializers.ValidationError({"parent": "A category cannot be its own parent."})
        # walk up to refuse cycles
        node, seen = parent, set()
        while node is not None and inst is not None:
            if node.id == inst.id or node.id in seen:
                raise serializers.ValidationError(
                    {"parent": "That would put the category inside itself."})
            seen.add(node.id)
            node = node.parent
        if parent is None and duty is None:
            raise serializers.ValidationError(
                {"duty_class": "A top-level category needs a duty class; "
                               "subcategories can inherit."})
        return attrs


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id", "company_name", "city", "country", "contact_person",
            "whatsapp_phone", "email", "min_order_qty", "lead_time_min",
            "lead_time_max", "incoterm", "payment_terms", "on_time_rate",
            "defect_rate", "categories", "is_active", "po_count", "avg_lead_days",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "on_time_rate", "defect_rate"]

    po_count = serializers.SerializerMethodField()
    avg_lead_days = serializers.SerializerMethodField()
    on_time_rate = serializers.SerializerMethodField()
    defect_rate = serializers.SerializerMethodField()

    def _stats(self, obj):
        cache = self.context.setdefault("_supplier_stats", {})
        if not cache:
            from .services import supplier_stats
            cache.update(supplier_stats())
        return cache.get(obj.id, {})

    @extend_schema_field(OpenApiTypes.INT)
    def get_po_count(self, obj):
        return self._stats(obj).get("po_count", 0)

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_avg_lead_days(self, obj):
        return self._stats(obj).get("avg_lead_days")

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_on_time_rate(self, obj):
        v = self._stats(obj).get("on_time_rate")
        return v if v is not None else (str(obj.on_time_rate) if obj.on_time_rate is not None
                                        else None)

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_defect_rate(self, obj):
        v = self._stats(obj).get("defect_rate")
        return v if v is not None else (str(obj.defect_rate) if obj.defect_rate is not None
                                        else None)

    def validate(self, attrs):
        lo = attrs.get("lead_time_min", getattr(self.instance, "lead_time_min", None))
        hi = attrs.get("lead_time_max", getattr(self.instance, "lead_time_max", None))
        if lo is not None and hi is not None and lo > hi:
            raise serializers.ValidationError(
                {"lead_time_min": "Lead-time min cannot exceed max."})
        return attrs


class ProductMediaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductMedia
        fields = ["id", "product", "url", "kind", "sort_order", "created_at"]
        read_only_fields = ["id", "created_at"]


class ProductSerializer(serializers.ModelSerializer):
    media = ProductMediaSerializer(many=True, read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    default_supplier_name = serializers.CharField(source="default_supplier.company_name",
                                                  read_only=True, allow_null=True, default=None)
    campaign_count = serializers.IntegerField(read_only=True, default=0)
    live_campaign_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Product
        fields = ["delivery_size", 
            "id", "sku_code", "title", "title_translations", "specs",
            "category", "category_name", "default_supplier", "default_supplier_name",
            "supplier_unit_cost_cny", "landed_cost_last", "local_retail_ref",
            "last_tier_price", "warranty_note", "is_active", "campaign_count",
            "live_campaign_count", "media", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class _ReorderRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    sort_order = serializers.IntegerField(min_value=0)
    parent = serializers.UUIDField(required=False, allow_null=True)


class CategoryReorderSerializer(serializers.Serializer):
    order = _ReorderRowSerializer(many=True, min_length=1)


class ProductBulkImportSerializer(serializers.Serializer):
    rows = serializers.ListField(child=serializers.DictField(), min_length=1, max_length=2000)
    update_existing = serializers.BooleanField(required=False, default=False)
