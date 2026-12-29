# product_api/admin.py
from django.contrib import admin
from django.db.models import Q, Sum, Value
from django.db.models.functions import Coalesce, Trim

from .models import (
    Product, ProductPriceHistory, ProductVariant,
    Brand, ProductImage,
    Attribute, AttributeValue, ProductAttributeValue,
    # InventoryMovement
)
from .services.product import set_product_image_default
from .services.product_image import set_product_image_resolution


class DescriptionFilter(admin.SimpleListFilter):
    """Filter brands by whether description has content.

    Blank and whitespace-only descriptions are treated as null.
    """
    title = 'description'
    parameter_name = 'description_status'

    def lookups(self, request, model_admin):
        return [
            ('empty', 'Without description'),
            ('filled', 'With description'),
        ]

    def queryset(self, request, queryset):
        empty = Q(description__isnull=True) | Q(trimmed_description='')

        if self.value() == 'empty':
            return queryset.annotate(
                trimmed_description=Trim('description')).filter(empty)
        if self.value() == 'filled':
            return queryset.annotate(
                trimmed_description=Trim('description')).exclude(empty)
        return queryset


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'is_active', 'created_at']
    list_filter = ['is_active', DescriptionFilter, 'created_at']
    search_fields = ['name', 'description']
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ['created_at', 'updated_at', 'created_by', 'updated_by']

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'get_categories', 'view_count',
                    'current_selling_price', 'is_active']
    list_display_links = ['name',]
    list_filter = ['is_active',]
    search_fields = ['name', 'warranty']
    # A discount is changed only through the API endpoints that need the
    # set_product_discount permission (issue #955).
    readonly_fields = [
        'discount_type', 'discount_value',
        'discount_starts_at', 'discount_ends_at',
    ]

    def get_categories(self, obj):
        return ", ".join(c.name for c in obj.categories.all())

    get_categories.short_description = "Categories"


@admin.register(ProductPriceHistory)
class ProductPriceHistoryAdmin(admin.ModelAdmin):
    list_display = ['product', 'price', 'changed_at', 'changed_by']
    list_filter = ['changed_at']
    search_fields = ['product__name']


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = ['sku', 'product', 'color',
                    'size', 'current_stock', 'is_active']
    list_filter = ['is_active', 'product']
    search_fields = ['sku', 'product__name']

    def current_stock(self, obj):
        return obj.movements.aggregate(
            stock=Coalesce(Sum('quantity'), Value(0))
        )['stock']

    current_stock.short_description = 'Current Stock'


@admin.register(ProductImage)
class ProductImageAdmin(admin.ModelAdmin):
    list_display = [
        'product', 'image', 'display_order', 'is_default', 'is_active']
    list_filter = ['is_active', 'is_default',]
    search_fields = ['product__name', 'alt_text']
    readonly_fields = ['created_at', 'updated_at', 'created_by', 'updated_by']

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        if 'image' in form.changed_data:
            set_product_image_resolution(obj)
        if obj.is_default:
            set_product_image_default(obj, updated_by=request.user)


# @admin.register(InventoryMovement)
# class InventoryMovementAdmin(admin.ModelAdmin):
#     list_display = ['product_variant', 'quantity',
#                     'movement_type', 'created_at', 'created_by']
#     list_filter = ['movement_type', 'created_at']
#     search_fields = ['product_variant__sku']
#     readonly_fields = ['created_at', 'created_by']


class NoAdminDeleteMixin:
    """
    No hard delete from the Django admin for attributes: the default
    delete cascades through ``ProductAttributeValue`` and silently
    erases the specifications of active products, which the API
    (`delete_attribute`, `delete_attribute_value`) refuses to do
    (issue #862).
    """

    def has_delete_permission(self, request, obj=None):
        return False


class AttributeValueInline(NoAdminDeleteMixin, admin.TabularInline):
    model = AttributeValue
    fields = ('value', 'slug', 'display_order', 'is_active')
    readonly_fields = ('slug',)
    extra = 0


@admin.register(Attribute)
class AttributeAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = (
        'name', 'slug', 'group', 'unit', 'is_filterable', 'display_order',
        'is_active',
    )
    list_filter = ('is_filterable', 'is_active', 'group')
    search_fields = ('name', 'slug', 'group')
    readonly_fields = (
        'slug', 'created_at', 'updated_at', 'created_by', 'updated_by',
        'deleted_at',
    )
    inlines = [AttributeValueInline]


@admin.register(AttributeValue)
class AttributeValueAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = (
        'value', 'attribute', 'slug', 'numeric_value', 'display_order',
        'is_active',
    )
    list_filter = ('attribute', 'is_active')
    search_fields = ('value', 'slug', 'attribute__name')
    readonly_fields = (
        'slug', 'normalized_value', 'numeric_value', 'created_at',
        'updated_at', 'created_by', 'updated_by', 'deleted_at',
    )
    list_select_related = ('attribute',)


@admin.register(ProductAttributeValue)
class ProductAttributeValueAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = ('product', 'value', 'created_at')
    search_fields = ('product__name', 'value__value', 'value__attribute__name')
    autocomplete_fields = ('product', 'value')
    list_select_related = ('product', 'value__attribute')
