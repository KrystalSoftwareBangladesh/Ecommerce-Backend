# product_api/serializers/brand.py
from rest_framework import serializers

from category_api.models import Category
from category_api.serializers.category import CategorySummarySerializer
from product_api.services import BrandService

from product_api.models import Brand


class BrandListSerializer(serializers.ModelSerializer):
    product_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Brand
        fields = [
            'id',
            'name',
            "logo",
            'slug',
            'display_order',
            'is_active',
            'created_at',
            'product_count',
        ]
        read_only_fields = [
            'id',
            'created_at',
            'product_count',
        ]


class BrandDetailSerializer(serializers.ModelSerializer):
    created_by = serializers.StringRelatedField(read_only=True)
    updated_by = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Brand
        fields = [
            'id',
            'name',
            'slug',
            "logo",
            'description',
            'display_order',
            'is_active',
            'created_at',
            'updated_at',
            'created_by',
            'updated_by',
        ]
        read_only_fields = [
            'id',
            'created_at',
            'updated_at',
            'created_by',
            'updated_by',
        ]


class BrandCreateUpdateSerializer(serializers.ModelSerializer):
    display_order = serializers.IntegerField(
        required=False,
        min_value=1,
    )
    slug = serializers.CharField(
        required=False,
        allow_blank=True
    )

    class Meta:
        model = Brand
        fields = [
            'id',
            'name',
            "logo",
            'slug',
            'description',
            'display_order',
            'is_active',
        ]
        read_only_fields = [
            'id', 'is_active',
        ]

    def validate_name(self, value):
        qs = Brand.objects.filter(name__iexact=value)

        # Exclude current instance when updating
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if qs.exists():
            raise serializers.ValidationError(
                "A brand with this name already exists."
            )
        return value

    def validate(self, attrs):
        instance = self.instance

        if instance and 'slug' in attrs and attrs['slug']:
            raise serializers.ValidationError(
                {'slug': 'Slug cannot be updated once created.'}
            )

        return attrs

    def create(self, validated_data):
        return BrandService.create_brand(
            validated_data=validated_data,
            user=self.context["request"].user,
        )

    def update(self, instance, validated_data):
        return BrandService.update_brand(
            instance=instance,
            validated_data=validated_data,
            user=self.context["request"].user,
        )


class BrandSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Brand
        fields = [
            'id', 'name', 'slug',
        ]


class BrandCategorySerializer(CategorySummarySerializer):
    """A category offered as a filter on the brand page (issue #969)."""

    class Meta(CategorySummarySerializer.Meta):
        model = Category
        fields = CategorySummarySerializer.Meta.fields + ["parent"]
        read_only_fields = fields


class BrandPriceRangeSerializer(serializers.Serializer):
    brand_id = serializers.IntegerField()
    min_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )
    max_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )


class BrandReorderSerializer(serializers.Serializer):
    brand_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=1000,
        help_text=(
            "Brand ids in their new order. May be a subset (e.g. one "
            "admin page): those brands keep the positions they hold."
        ),
    )


class BrandReorderResultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    display_order = serializers.IntegerField()


class BrandSummaryCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    active = serializers.IntegerField()
    inactive = serializers.IntegerField()
    with_products = serializers.IntegerField()
    without_products = serializers.IntegerField()
