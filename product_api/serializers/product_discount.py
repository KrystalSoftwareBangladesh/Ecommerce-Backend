# product_api/serializers/product_discount.py
from rest_framework import serializers

from product_api.models import DiscountType


class ProductDiscountSerializer(serializers.Serializer):
    """The discount a staff member sets (issue #955)."""

    discount_type = serializers.ChoiceField(choices=DiscountType.choices)
    discount_value = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0,
        help_text="Amount off (FLAT) or percent off (PERCENTAGE).",
    )
    starts_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None,
        help_text="Scheduled discounts: the first instant it applies.",
    )
    ends_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None,
        help_text="Scheduled discounts: the instant it stops applying. "
                  "Give both dates or neither (permanent).",
    )

    def validate_discount_value(self, value):
        if value <= 0:
            raise serializers.ValidationError(
                'The discount must be greater than 0.'
            )
        return value

    def validate(self, attrs):
        if (
            attrs['discount_type'] == DiscountType.PERCENTAGE
            and attrs['discount_value'] >= 100
        ):
            raise serializers.ValidationError({
                'discount_value': 'A percentage must be below 100.',
            })
        starts, ends = attrs.get('starts_at'), attrs.get('ends_at')
        if (starts is None) != (ends is None):
            raise serializers.ValidationError({
                'ends_at': 'Give both a start and an end, or neither '
                           'for a permanent discount.',
            })
        if starts is not None and ends <= starts:
            raise serializers.ValidationError({
                'ends_at': 'The end must be after the start.',
            })
        return attrs


class ProductIdsSerializer(serializers.Serializer):
    product_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
        max_length=100,
        help_text="1-100 product ids.",
    )
    dry_run = serializers.BooleanField(required=False, default=False)


class ProductBulkDiscountSerializer(
    ProductIdsSerializer, ProductDiscountSerializer
):
    """Product ids plus the discount to set on all of them."""


class ProductBulkDiscountItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ProductBulkDiscountBlockedSerializer(
    ProductBulkDiscountItemSerializer
):
    reason = serializers.CharField()
    message = serializers.CharField()


class ProductBulkDiscountResultSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    to_change = ProductBulkDiscountItemSerializer(many=True)
    blocked = ProductBulkDiscountBlockedSerializer(many=True)
    updated = serializers.IntegerField()


class ProductBulkDiscountRemoveResultSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    to_change = ProductBulkDiscountItemSerializer(many=True)
    unchanged = ProductBulkDiscountItemSerializer(many=True)
    updated = serializers.IntegerField()
