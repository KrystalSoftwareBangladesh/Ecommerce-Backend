# customer_api/serializers/customer_activity.py
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from product_api.serializers import ProductDefaultImageSerializer


class CustomerActivityProductSerializer(serializers.Serializer):
    """Slim product for the staff cart and wishlist views."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    slug = serializers.CharField()
    current_selling_price = serializers.DecimalField(
        max_digits=12, decimal_places=2
    )
    default_image = serializers.SerializerMethodField()

    @extend_schema_field(ProductDefaultImageSerializer(allow_null=True))
    def get_default_image(self, obj):
        images = getattr(obj, "_default_images", [])
        if not images:
            return None
        return ProductDefaultImageSerializer(
            images[0], context=self.context
        ).data


class CustomerCartItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    product = CustomerActivityProductSerializer()
    quantity = serializers.IntegerField()
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    line_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    added_at = serializers.DateTimeField(source="created_at")


class CustomerCartSerializer(serializers.Serializer):
    """Response of `GET /api/v1/customers/{id}/cart/` (read-only)."""

    id = serializers.IntegerField(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)
    items = CustomerCartItemSerializer(many=True)
    total_quantity = serializers.IntegerField()
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2)


class CustomerWishlistItemSerializer(serializers.Serializer):
    """One item of `GET /api/v1/customers/{id}/wishlist/`."""

    id = serializers.IntegerField()
    product = CustomerActivityProductSerializer()
    added_at = serializers.DateTimeField(source="created_at")
