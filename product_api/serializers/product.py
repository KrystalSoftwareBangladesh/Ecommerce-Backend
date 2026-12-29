# product_api/serializers/product.py
from django.db import transaction

from drf_spectacular.utils import extend_schema_field

from rest_framework import serializers

from category_api.models import Category
from origin_api.models import Origin
from product_api.models import (
    Product, ProductPriceHistory, ProductVariant, Brand, AttributeValue,
)
from category_api.serializers import CategorySummarySerializer
from product_api.serializers.product_image import ProductDefaultImageSerializer
from product_api.serializers.brand import BrandSummarySerializer
from product_api.serializers.campaign_summary import (
    CampaignSummarySerializer,
)
from origin_api.serializers import OriginSummarySerializer
from product_api.serializers.attribute import ProductAttributeSerializer
from product_api.utils.price_visibility import can_see_upcoming_prices
from product_api.services import pricing
from product_api.services.attribute import (
    get_product_attributes,
    set_product_attribute_values,
)


class ProductVariantSerializer(serializers.ModelSerializer):
    """Serializer for ProductVariant - used for nested creation"""
    class Meta:
        model = ProductVariant
        fields = ['id', 'name', 'sku', 'color', 'size']
        extra_kwargs = {
            'id': {'read_only': True}
        }

    def validate_sku(self, value):
        """Validate SKU uniqueness"""
        qs = ProductVariant.objects.filter(sku__iexact=value, is_active=True)

        # If we're updating, exclude the current instance
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if hasattr(self, 'parent') and hasattr(self.parent, 'instance'):
            qs = qs.exclude(product=self.parent.instance)

        if qs.exists():
            raise serializers.ValidationError(
                "A variant with this SKU already exists."
            )
        return value


class UpcomingPriceVisibilityMixin:
    """
    Hides an upcoming product's price from consumers who cannot edit
    it.

    Rule: you can see an upcoming product's price iff you can set it
    (``product_api.change_product``). For every other consumer
    ``current_selling_price`` is serialized as ``None`` - the price is
    kept on the model for staff but never sent to the storefront.
    """

    def upcoming_price_visible(self, product):
        if not product.is_upcoming:
            return True
        request = self.context.get('request')
        return can_see_upcoming_prices(getattr(request, 'user', None))

    @extend_schema_field(serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True))
    def get_current_selling_price(self, product):
        if self.upcoming_price_visible(product):
            return product.current_selling_price
        return None

    # --- Discount prices (issue #955) ---------------------------------
    # ``current_selling_price`` above stays the regular price; these
    # report the price a customer pays. An upcoming product's price is
    # hidden from consumers who cannot see it, so nothing is derived
    # from it for them either.

    @extend_schema_field(serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True))
    def get_effective_price(self, product):
        if self.upcoming_price_visible(product):
            return pricing.effective_price(product)
        return None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_discount_percent(self, product):
        if self.upcoming_price_visible(product):
            return pricing.discount_percent(product)
        return None

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_discount_ends_at(self, product):
        if not self.upcoming_price_visible(product):
            return None
        result = pricing.resolve_price(product)
        if result.source != pricing.SOURCE_REGULAR and result.ends_at:
            return serializers.DateTimeField().to_representation(
                result.ends_at
            )
        return None

    @extend_schema_field(CampaignSummarySerializer(allow_null=True))
    def get_campaign(self, product):
        """The live campaign whose price applies to the product now."""
        if not self.upcoming_price_visible(product):
            return None
        result = pricing.resolve_price(product)
        if result.campaign is None:
            return None
        return CampaignSummarySerializer(result.campaign).data

    @extend_schema_field(CampaignSummarySerializer(allow_null=True))
    def get_scheduled_campaign(self, product):
        """A scheduled campaign the product is in; staff only."""
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (
            user and user.is_authenticated
            and user.has_perm('campaign_api.view_campaign')
        ):
            return None
        campaign = pricing.scheduled_campaign(product)
        if campaign is None:
            return None
        return CampaignSummarySerializer(campaign).data

    @extend_schema_field(serializers.BooleanField())
    def get_is_on_sale(self, product):
        return (
            self.upcoming_price_visible(product)
            and pricing.discount_applies(product)
        )


class ProductListSerializer(
    UpcomingPriceVisibilityMixin, serializers.ModelSerializer
):
    default_image = serializers.SerializerMethodField()
    current_selling_price = serializers.SerializerMethodField()
    effective_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    discount_ends_at = serializers.SerializerMethodField()
    is_on_sale = serializers.SerializerMethodField()
    campaign = serializers.SerializerMethodField()
    scheduled_campaign = serializers.SerializerMethodField()
    origin = OriginSummarySerializer(read_only=True)
    average_rating = serializers.FloatField(read_only=True)
    total_reviews = serializers.IntegerField(read_only=True)
    wishlist = serializers.BooleanField(read_only=True)
    in_cart = serializers.BooleanField(read_only=True)

    class Meta:
        model = Product
        fields = [
            'id', 'name', 'slug', 'current_selling_price', 'effective_price',
            'discount_percent', 'discount_ends_at', 'is_on_sale',
            'campaign', 'scheduled_campaign',
            'default_image', 'origin', "average_rating", "total_reviews",
            "wishlist", "in_cart",
            'short_description', 'is_out_of_stock', 'is_upcoming',
            'warranty',
        ]

    @extend_schema_field(ProductDefaultImageSerializer)
    def get_default_image(self, obj):
        default_images = getattr(obj, '_default_images', [])
        if not default_images:
            return None
        return ProductDefaultImageSerializer(
            default_images[0],
            context=self.context).data


class ProductDetailSerializer(
    UpcomingPriceVisibilityMixin, serializers.ModelSerializer
):
    categories = CategorySummarySerializer(many=True)
    origin = OriginSummarySerializer(read_only=True)
    brand = BrandSummarySerializer(read_only=True)
    current_selling_price = serializers.SerializerMethodField()
    effective_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    is_on_sale = serializers.SerializerMethodField()
    campaign = serializers.SerializerMethodField()
    scheduled_campaign = serializers.SerializerMethodField()
    wishlist = serializers.BooleanField(read_only=True)
    in_cart = serializers.BooleanField(read_only=True)
    attributes = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = '__all__'
        read_only_fields = [
            'created_at',
            'updated_at',
            'is_active',
            'wishlist',
            'in_cart',
        ]

    @extend_schema_field(ProductAttributeSerializer(many=True))
    def get_attributes(self, obj):
        return get_product_attributes(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # The raw discount settings (a scheduled sale included) are for
        # staff who can set them; everyone else gets only the computed
        # price. ``discount_ends_at`` is the one raw field the
        # storefront needs, and ``get_discount_ends_at`` only reports it
        # while the discount applies, so it is replaced here.
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        can_set = bool(
            user and user.is_authenticated
            and user.has_perm('product_api.set_product_discount')
        )
        if not can_set:
            for field in (
                'discount_type', 'discount_value', 'discount_starts_at',
            ):
                data.pop(field, None)
            data['discount_ends_at'] = self.get_discount_ends_at(instance)
        return data


class ProductWriteSerializer(serializers.ModelSerializer):
    """
    Shared configuration for the product write serializers.

    Not used directly - see ProductCreateSerializer and
    ProductUpdateSerializer.
    """

    categories = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(is_active=True),
        many=True,
        required=False
    )
    origin = serializers.PrimaryKeyRelatedField(
        queryset=Origin.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )
    brand = serializers.PrimaryKeyRelatedField(
        queryset=Brand.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )
    attribute_value_ids = serializers.PrimaryKeyRelatedField(
        queryset=AttributeValue.objects.filter(
            deleted_at__isnull=True,
            attribute__deleted_at__isnull=True,
        ),
        many=True,
        required=False,
        write_only=True,
        help_text="Replaces the product's attribute values when given.",
    )

    class Meta:
        model = Product
        fields = [
            'id', 'name', 'description', 'short_description',
            'specifications', 'categories', 'origin',
            'current_selling_price', 'brand', 'attribute_value_ids',
            'is_out_of_stock', 'is_upcoming', 'warranty',
        ]
        extra_kwargs = {
            'id': {'read_only': True}
        }

    def validate_name(self, value):
        qs = Product.objects.filter(name__iexact=value, is_active=True)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "A product with this name already exists.")
        return value

    def to_representation(self, instance):
        """Customize the output representation"""
        representation = super().to_representation(instance)

        # Include only active variants in the response
        if instance.pk:
            active_variants = instance.variants.filter(is_active=True)
            representation['variants'] = ProductVariantSerializer(
                active_variants, many=True
            ).data
            representation['attributes'] = get_product_attributes(instance)

        return representation


class ProductCreateSerializer(ProductWriteSerializer):
    """
    Create a product, optionally with its initial set of variants.
    """

    variants = ProductVariantSerializer(many=True, required=False)

    class Meta(ProductWriteSerializer.Meta):
        fields = ProductWriteSerializer.Meta.fields + ['variants']

    def validate_variants(self, variants):
        """
        Reject duplicate SKUs inside a single payload.

        Each nested variant validates its SKU against the database, but
        nothing compares the incoming variants against each other.
        """
        seen = set()
        duplicates = set()

        for variant in variants:
            sku = variant.get('sku')
            if not sku:
                continue

            key = sku.lower()
            if key in seen:
                duplicates.add(sku)

            seen.add(key)

        if duplicates:
            raise serializers.ValidationError(
                "Duplicate SKUs in this request: "
                f"{', '.join(sorted(duplicates))}."
            )

        return variants

    @transaction.atomic
    def create(self, validated_data):
        variants_data = validated_data.pop('variants', [])
        categories = validated_data.pop('categories', [])
        attribute_values = validated_data.pop('attribute_value_ids', None)
        product = Product.objects.create(**validated_data)

        if categories:
            product.categories.set(categories)

        if attribute_values:
            set_product_attribute_values(
                product=product, attribute_values=attribute_values,
            )

        ProductPriceHistory.objects.create(
            product=product,
            price=product.current_selling_price,
            changed_by=self.context['request'].user
        )

        if variants_data:
            variants_to_create = []
            for variant_data in variants_data:
                variants_to_create.append(
                    ProductVariant(product=product, **variant_data)
                )
            ProductVariant.objects.bulk_create(variants_to_create)

        return product


class ProductUpdateSerializer(ProductWriteSerializer):
    """
    Update a product. Variants are read-only here and are managed through
    the product-variants endpoint.
    """

    # Read-only: `ModelSerializer.update()` refuses writable nested fields,
    # so accepting variants here raised an AssertionError instead of
    # updating anything. Variants have their own CRUD endpoint.
    variants = ProductVariantSerializer(many=True, read_only=True)

    class Meta(ProductWriteSerializer.Meta):
        fields = ProductWriteSerializer.Meta.fields + ['variants']

    def validate(self, attrs):
        if 'variants' in getattr(self, 'initial_data', {}):
            raise serializers.ValidationError({
                'variants': (
                    "Variants cannot be changed through this endpoint. "
                    "Use /api/v1/product-variants/ instead."
                )
            })

        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        old_price = instance.current_selling_price
        categories = validated_data.pop('categories', None)
        attribute_values = validated_data.pop('attribute_value_ids', None)
        instance = super().update(instance, validated_data)

        if categories is not None:
            instance.categories.set(categories)

        if attribute_values is not None:
            set_product_attribute_values(
                product=instance, attribute_values=attribute_values,
            )

        new_price = instance.current_selling_price
        if old_price != new_price:
            ProductPriceHistory.objects.create(
                product=instance,
                price=new_price,
                changed_by=self.context['request'].user
            )

        return instance


class ProductPriceHistoryListSerializer(serializers.ModelSerializer):
    """One price change of a product, for the staff price-history
    endpoint (issue #944)."""

    changed_by = serializers.StringRelatedField()

    class Meta:
        model = ProductPriceHistory
        fields = ['id', 'price', 'changed_at', 'changed_by']
        read_only_fields = fields


class ProductVariantListSerializer(serializers.ModelSerializer):
    product = serializers.StringRelatedField()
    current_stock = serializers.IntegerField(read_only=True)

    class Meta:
        model = ProductVariant
        fields = [
            'id', 'product', 'name', 'sku', 'color', 'size', 'current_stock'
        ]


class ProductVariantDetailSerializer(serializers.ModelSerializer):
    product = serializers.StringRelatedField()
    current_stock = serializers.IntegerField(read_only=True)

    class Meta:
        model = ProductVariant
        fields = '__all__'
        read_only_fields = ['created_at',
                            'updated_at', 'is_active', 'current_stock']


class ProductVariantCreateUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductVariant
        fields = ['id', 'product', 'name', 'sku', 'color', 'size']

    def validate_sku(self, value):
        qs = ProductVariant.objects.filter(sku__exact=value, is_active=True)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "A variant with this SKU already exists.")
        return value


class TopSellingProductsQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False,
        default=90,
        min_value=1,
        max_value=365,
    )


class TopSellingProductSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    slug = serializers.SlugField()
    default_image = serializers.URLField(
        allow_null=True,
    )
    sold_units = serializers.IntegerField()
    order_count = serializers.IntegerField()


class TopSellingProductsPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class TopSellingProductsDataSerializer(serializers.Serializer):
    period = TopSellingProductsPeriodSerializer()
    products = TopSellingProductSerializer(many=True)


class TopSellingProductsReportSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    # data = serializers.DictField()
    data = TopSellingProductsDataSerializer()


class RestockInsightQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False,
        default=90,
        min_value=1,
        max_value=365,
    )
    cover_days = serializers.IntegerField(
        required=False,
        default=7,
        min_value=1,
        max_value=90,
    )


class RestockInsightProductSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    slug = serializers.SlugField()
    sold_units = serializers.IntegerField()
    current_stock = serializers.IntegerField()
    days_of_cover = serializers.FloatField()


class RestockInsightPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class RestockInsightDataSerializer(serializers.Serializer):
    period = RestockInsightPeriodSerializer()
    cover_days = serializers.IntegerField()
    products = RestockInsightProductSerializer(many=True)


class RestockInsightReportSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    data = RestockInsightDataSerializer()


class ProductCategoriesQuerySerializer(serializers.Serializer):
    product_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
    )
    slugs = serializers.ListField(
        child=serializers.CharField(),
        required=False,
    )

    def to_internal_value(self, data):
        # Each parameter accepts one comma-separated list
        # (?product_ids=1,2); repeated parameters are rejected.
        normalized = {}
        for field_name in ('product_ids', 'slugs'):
            if hasattr(data, 'getlist'):
                raw_values = data.getlist(field_name)
            else:
                value = data.get(field_name)
                raw_values = [] if value is None else [value]
            if len(raw_values) > 1:
                raise serializers.ValidationError({
                    field_name: (
                        'Provide a single comma-separated value.'
                    ),
                })
            raw = raw_values[0] if raw_values else ''
            values = [
                item.strip()
                for item in raw.split(',')
                if item.strip()
            ]
            if values:
                normalized[field_name] = list(dict.fromkeys(values))
        return super().to_internal_value(normalized)

    def validate(self, attrs):
        has_ids = bool(attrs.get('product_ids'))
        has_slugs = bool(attrs.get('slugs'))
        if has_ids == has_slugs:
            raise serializers.ValidationError(
                'Provide exactly one of product_ids or slugs.'
            )
        return attrs


class ProductCategoriesDataSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_slug = serializers.CharField()
    categories = CategorySummarySerializer(many=True)


class ProductCategoriesReportSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    data = ProductCategoriesDataSerializer(many=True)


class ProductOverviewBestSellerSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    slug = serializers.SlugField()
    sold_units = serializers.IntegerField()


class ProductOverviewSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    new_last_30_days = serializers.IntegerField()
    available = serializers.IntegerField()
    out_of_stock = serializers.IntegerField()
    upcoming = serializers.IntegerField()
    zero_price = serializers.IntegerField()
    needs_attention = serializers.IntegerField()
    no_image = serializers.IntegerField()
    no_category = serializers.IntegerField()
    no_brand = serializers.IntegerField()
    no_warranty = serializers.IntegerField()
    pending_reviews = serializers.IntegerField(allow_null=True)
    unanswered_questions = serializers.IntegerField(allow_null=True)
    best_seller_30d = ProductOverviewBestSellerSerializer(allow_null=True)


class ProductBulkBrandUpdateSerializer(serializers.Serializer):
    product_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
        max_length=100,
        help_text="1-100 product ids.",
    )
    brand = serializers.PrimaryKeyRelatedField(
        queryset=Brand.objects.filter(is_active=True),
        allow_null=True,
        help_text="An active brand id, or null to clear the brand.",
    )
    dry_run = serializers.BooleanField(required=False, default=False)


class ProductBulkBrandRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ProductBulkBrandChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    current_brand = ProductBulkBrandRefSerializer(allow_null=True)


class ProductBulkBrandUnchangedSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ProductBulkBrandUpdateResultSerializer(serializers.Serializer):
    brand = ProductBulkBrandRefSerializer(allow_null=True)
    dry_run = serializers.BooleanField()
    to_change = ProductBulkBrandChangeSerializer(many=True)
    unchanged = ProductBulkBrandUnchangedSerializer(many=True)
    updated = serializers.IntegerField()


class ProductBulkWarrantyUpdateSerializer(serializers.Serializer):
    product_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        min_length=1,
        max_length=100,
        help_text="1-100 product ids.",
    )
    warranty = serializers.CharField(
        max_length=100,
        allow_blank=True,
        help_text="Short warranty text, or an empty string to clear it.",
    )
    dry_run = serializers.BooleanField(required=False, default=False)


class ProductBulkWarrantyChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    current_warranty = serializers.CharField(allow_blank=True)


class ProductBulkWarrantyUpdateResultSerializer(serializers.Serializer):
    warranty = serializers.CharField(allow_blank=True)
    dry_run = serializers.BooleanField()
    to_change = ProductBulkWarrantyChangeSerializer(many=True)
    unchanged = ProductBulkBrandUnchangedSerializer(many=True)
    updated = serializers.IntegerField()
