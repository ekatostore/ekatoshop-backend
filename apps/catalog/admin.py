from django.contrib import admin

from .models import Category, DutyClass, Product, ProductMedia, Supplier


class ProductMediaInline(admin.TabularInline):
    model = ProductMedia
    extra = 0


@admin.register(DutyClass)
class DutyClassAdmin(admin.ModelAdmin):
    list_display = ("name", "duty_rate", "included_in_landed_cost")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "parent", "sort_order", "duty_class")
    list_filter = ("duty_class",)
    search_fields = ("name",)


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ("company_name", "country", "min_order_qty", "on_time_rate", "is_active")
    list_filter = ("is_active", "country")
    search_fields = ("company_name", "contact_person")
    filter_horizontal = ("categories",)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku_code", "title", "category", "default_supplier", "is_active")
    list_filter = ("is_active", "category")
    search_fields = ("sku_code", "title")
    inlines = [ProductMediaInline]
