# checkout_api/serializers/order.py
"""
Storefront order serializers.

These serializers are customer-facing. They do NOT
expose internal accounting, reservation, or
staff-only fields.
"""
from rest_framework import serializers

from drf_spectacular.utils import extend_schema_field

from product_api.services.product_image import (
    get_product_thumbnail_url,
    thumbnail_images_prefetch,
)
from sale_api.serializers import SaleStatusOptionSerializer


class OrderUserSerializer(serializers.Serializer):
    """Schema shape of the customer's user on an order."""

    id = serializers.IntegerField()
    username = serializers.CharField()


class OrderCreateSerializer(serializers.Serializer):
    """
    Input serializer for POST /checkout/confirm/.
    """
    shipping_address_id = serializers.IntegerField(
        required=True,
        help_text=(
            "ID of the customer's shipping address."
        ),
    )
    shipping_method_id = serializers.IntegerField(
        required=True,
        help_text=(
            "ID of the selected shipping method."
        ),
    )
    billing_address_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        default=None,
        help_text=(
            "ID of one of the customer's BILLING addresses. "
            "Omit or null: same as the shipping address."
        ),
    )
    idempotency_key = serializers.CharField(
        required=True,
        max_length=255,
        help_text=(
            "Client-provided unique key for "
            "idempotent order creation."
        ),
    )
    notes = serializers.CharField(
        required=False,
        default='',
        allow_blank=True,
        help_text="Optional order notes.",
    )


class OrderItemVariantSerializer(
    serializers.Serializer
):
    id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField(
        allow_blank=True, allow_null=True
    )


class OrderItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    product_variant = OrderItemVariantSerializer()
    product_name = serializers.CharField()
    product_slug = serializers.CharField(allow_null=True)
    product_image = serializers.URLField(allow_null=True)
    quantity = serializers.IntegerField()
    unit_price = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )
    original_unit_price = serializers.DecimalField(
        max_digits=15, decimal_places=2, allow_null=True
    )
    campaign_name = serializers.CharField(allow_blank=True)
    line_total = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )


class OrderPricingSerializer(serializers.Serializer):
    subtotal = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )
    shipping_charge = serializers.DecimalField(
        max_digits=12, decimal_places=2
    )
    discount_total = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )
    tax_total = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )
    grand_total = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )


class OrderShippingMethodSerializer(
    serializers.Serializer
):
    id = serializers.IntegerField()
    name = serializers.CharField()
    code = serializers.CharField()


class OrderShippingAddressSerializer(
    serializers.Serializer
):
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    company = serializers.CharField(
        allow_blank=True
    )
    address_1 = serializers.CharField()
    address_2 = serializers.CharField(
        allow_blank=True
    )
    city = serializers.CharField()
    state = serializers.CharField(
        allow_blank=True
    )
    postcode = serializers.CharField()
    country = serializers.CharField()
    phone = serializers.CharField(
        allow_blank=True
    )


class OrderCustomerSerializer(
    serializers.Serializer
):
    id = serializers.IntegerField()
    user = serializers.SerializerMethodField()

    @extend_schema_field(OrderUserSerializer())
    def get_user(self, obj):
        return {
            'id': obj.user_id,
            'username': obj.user.username,
        }


class OrderDetailSerializer(serializers.Serializer):
    """
    Response serializer for order detail.
    Exposes approved fields only — no accounting
    internals, no reservation data, no staff-only
    fields.
    """
    id = serializers.IntegerField()
    invoice_number = serializers.CharField(
        allow_null=True
    )
    status = serializers.CharField()
    payment_status = serializers.CharField()
    channel = serializers.CharField()
    customer = OrderCustomerSerializer()
    items = serializers.SerializerMethodField()
    shipping_address = serializers.SerializerMethodField()
    billing_address = serializers.SerializerMethodField()
    pricing = serializers.SerializerMethodField()
    shipping_method = serializers.SerializerMethodField()
    notes = serializers.CharField(
        allow_blank=True, allow_null=True
    )
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    allowed_next_statuses = (
        serializers.SerializerMethodField()
    )

    @extend_schema_field(
        OrderItemSerializer(many=True)
    )
    def get_items(self, obj):
        request = self.context.get('request')
        sale_items = obj.items.select_related(
            'product_variant',
            'product_variant__product',
        ).prefetch_related(
            thumbnail_images_prefetch('product_variant__product__images'),
        )
        result = []
        for item in sale_items:
            variant = item.product_variant
            result.append({
                'id': item.id,
                'product_variant': {
                    'id': variant.id,
                    'sku': variant.sku,
                    'name': variant.name,
                },
                'product_name': (
                    variant.product.name
                ),
                'product_slug': variant.product.slug,
                'product_image': get_product_thumbnail_url(
                    variant.product, request,
                ),
                'quantity': item.quantity,
                'unit_price': item.unit_price,
                'original_unit_price': item.original_unit_price,
                'campaign_name': item.campaign_name,
                'line_total': item.line_total,
            })
        return result

    @extend_schema_field(OrderShippingAddressSerializer())
    def get_shipping_address(self, obj):
        snapshot = (
            obj.shipping_address_snapshot or {}
        )
        return snapshot

    @extend_schema_field(OrderShippingAddressSerializer(allow_null=True))
    def get_billing_address(self, obj):
        # {} on orders placed before billing addresses were stored.
        return obj.billing_address_snapshot or None

    @extend_schema_field(OrderShippingMethodSerializer())
    def get_shipping_method(self, obj):
        snapshot = obj.shipping_method_snapshot or {}
        if not snapshot:
            return None
        return snapshot

    @extend_schema_field(OrderPricingSerializer())
    def get_pricing(self, obj):
        return {
            'subtotal': obj.subtotal_amount,
            'shipping_charge': (
                obj.shipping_amount
            ),
            'discount_total': obj.discount_amount,
            'tax_total': obj.tax_amount,
            'grand_total': obj.total_amount,
        }

    @extend_schema_field(
        SaleStatusOptionSerializer(many=True)
    )
    def get_allowed_next_statuses(self, obj):
        from sale_api.models import (
            get_next_sale_statuses,
        )
        next_statuses = get_next_sale_statuses(
            obj.status
        )
        # Storefront customers cannot initiate returns;
        # return processing remains a staff/POS workflow.
        if obj.channel == 'Website':
            next_statuses = [
                status for status in next_statuses
                if status.value != 'RETURNED'
            ]
        return [
            {
                'value': status.value,
                'label': status.label,
            }
            for status in next_statuses
        ]


class OrderListSerializer(serializers.Serializer):
    """
    Compact serializer for order history list.
    """
    id = serializers.IntegerField()
    invoice_number = serializers.CharField(
        allow_null=True
    )
    status = serializers.CharField()
    payment_status = serializers.CharField()
    total_amount = serializers.DecimalField(
        max_digits=15, decimal_places=2
    )
    item_count = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    @extend_schema_field(serializers.IntegerField())
    def get_item_count(self, obj):
        return obj.items.count()


class OrderCancelResponseSerializer(
    serializers.Serializer
):
    id = serializers.IntegerField()
    status = serializers.CharField()
    message = serializers.CharField()
