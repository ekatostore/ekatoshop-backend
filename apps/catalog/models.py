"""
Catalog & suppliers (Phase 2).

Products are a campaign-independent SKU master so a SKU can be relaunched
without rebuilding it. Categories are hierarchical and ordered (the order
drives the customer Browse screen); each carries a duty class that feeds
landed-cost estimates. Suppliers hold the trading terms that drive MOQ and
deadlines. Financial fields are Decimal (never float); nothing is hard-deleted
where history matters - Products/Suppliers deactivate.
"""
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.common.models import TimeStampedUUIDModel


class DutyClass(TimeStampedUUIDModel):
    name = models.CharField(max_length=60, unique=True)
    duty_rate = models.DecimalField(
        max_digits=5, decimal_places=2, validators=[MinValueValidator(0)],
        help_text="Import duty percent.")
    hs_codes = models.CharField(max_length=120, blank=True, help_text='e.g. "8517 · 8528"')
    applies_to = models.CharField(max_length=120, blank=True)
    included_in_landed_cost = models.BooleanField(default=True)

    class Meta(TimeStampedUUIDModel.Meta):
        verbose_name_plural = "duty classes"

    def __str__(self):
        return f"{self.name} ({self.duty_rate}%)"


def unique_category_slug(name, parent=None, *, exclude_id=None, taken=None):
    """
    "Laptops" -> "laptops". On a clash, a subcategory tries "<parent>-<name>"
    ("phone-accessories"), then a number is added ("laptops-2"). `taken` lets a
    migration check against slugs it has assigned but not saved yet.
    """
    from django.utils.text import slugify

    def free(candidate):
        if taken is not None and candidate in taken:
            return False
        qs = Category.objects.filter(slug=candidate)
        if exclude_id:
            qs = qs.exclude(id=exclude_id)
        return not qs.exists()

    base = (slugify(name) or "category")[:80]
    if free(base):
        return base
    if parent is not None:
        combined = f"{slugify(parent.name)}-{base}"[:80].strip("-")
        if combined and free(combined):
            return combined
    n = 2
    while not free(f"{base}-{n}"):
        n += 1
    return f"{base}-{n}"


DELIVERY_SIZES = [("small", "Small (phones, accessories)"), ("medium", "Medium (laptops, small appliances)"),
                  ("large", "Large (fridges, sofas, big TVs)"), ("xl", "Extra large (tricycles, motorbikes, vehicles)")]


class Category(TimeStampedUUIDModel):
    name = models.CharField(max_length=80)
    # Delivery price class for everything in this category (products can override).
    delivery_size = models.CharField(max_length=8, choices=DELIVERY_SIZES, default="medium")
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="children")
    sort_order = models.PositiveIntegerField(
        default=0, help_text="Drives the customer Browse order.")
    duty_class = models.ForeignKey(
        DutyClass, on_delete=models.PROTECT, related_name="categories", null=True, blank=True,
        help_text="Required on root categories; blank on a subcategory = inherit the parent's.")
    is_visible = models.BooleanField(default=True, help_text="Shown in customer Browse.")
    image_url = models.URLField(max_length=500, blank=True)
    slug = models.SlugField(
        max_length=90, unique=True,
        help_text="The category page's web address (/categories/<slug>). Set once from the name and "
                  "kept on rename - changing it breaks links and search rankings.")
    description = models.TextField(
        blank=True, max_length=600,
        help_text="Intro shown at the top of the category page; also its search-result description.")

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("sort_order", "name")
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                fields=["parent", "name"], name="uniq_category_parent_name"),
            # NULL parents are SQL-distinct, so root names need their own guard.
            models.UniqueConstraint(
                fields=["name"], condition=Q(parent__isnull=True),
                name="uniq_root_category_name"),
        ]

    def save(self, *args, **kwargs):
        # Set once; a rename keeps the address (links and search rankings depend on it).
        if not self.slug:
            self.slug = unique_category_slug(self.name, self.parent, exclude_id=self.id)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Supplier(TimeStampedUUIDModel):
    company_name = models.CharField(max_length=160)
    city = models.CharField(max_length=80, blank=True)
    country = models.CharField(max_length=2, blank=True, help_text="ISO-3166 alpha-2.")
    contact_person = models.CharField(max_length=120, blank=True)
    whatsapp_phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True, default="")

    min_order_qty = models.PositiveIntegerField(
        default=1, help_text="Feeds the MOQ suggestion (+10%).")
    lead_time_min = models.PositiveSmallIntegerField(null=True, blank=True)
    lead_time_max = models.PositiveSmallIntegerField(null=True, blank=True)
    incoterm = models.CharField(max_length=64, blank=True)   # code + named place, e.g. "FOB Guangzhou", "CIF Tema"
    payment_terms = models.CharField(max_length=60, blank=True)
    on_time_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    defect_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    categories = models.ManyToManyField(Category, blank=True, related_name="suppliers")
    is_active = models.BooleanField(default=True)

    class Meta(TimeStampedUUIDModel.Meta):
        pass

    def __str__(self):
        return self.company_name


class Product(TimeStampedUUIDModel):
    sku_code = models.CharField(max_length=24, unique=True)
    title = models.CharField(max_length=160)
    title_translations = models.JSONField(default=dict, blank=True)
    specs = models.JSONField(default=dict, blank=True)

    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    # Blank = the category's delivery size.
    delivery_size = models.CharField(max_length=8, choices=DELIVERY_SIZES, blank=True, default="")
    default_supplier = models.ForeignKey(
        Supplier, on_delete=models.SET_NULL, null=True, blank=True, related_name="products")

    supplier_unit_cost_cny = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="Ex-works unit price from the default supplier (CNY).")
    local_retail_ref = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="What it retails for locally (GHS), for price comparison.")
    landed_cost_last = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    last_tier_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    warranty_note = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(TimeStampedUUIDModel.Meta):
        pass

    def __str__(self):
        return f"{self.sku_code} - {self.title}"


class ProductMedia(TimeStampedUUIDModel):
    class Kind(models.TextChoices):
        IMAGE = "image", "Image"
        DOC = "doc", "Document"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="media")
    url = models.URLField(max_length=500)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.IMAGE)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("sort_order",)
        verbose_name_plural = "product media"

    def __str__(self):
        return f"{self.product.sku_code}:{self.kind}"


def effective_duty_class(category):
    """The category's own duty class, else the nearest ancestor's."""
    seen = set()
    while category is not None and category.id not in seen:
        if category.duty_class_id:
            return category.duty_class
        seen.add(category.id)
        category = category.parent
    return None
