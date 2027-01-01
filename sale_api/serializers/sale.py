# sale_api/serializers/sale.py
from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field

from EcommerceBackend.core.phone import is_valid_phone

from account_api.models import AccountType, ChartOfAccount
from product_api.models import ProductVariant
from product_api.services.product_image import get_product_thumbnail_url
from sale_api.models import (
    PaymentMethod,
    Sale,
    SaleItem,
    SaleStatus,
    get_next_sale_statuses,
)
from customer_api.serializers import (
    CustomerProfileDetailSerializer,
    CustomerProfileListSerializer,
)


CUSTOMER_PHONE_REQUIRED_MESSAGE = (
    "This customer has no valid phone number. Add one to the customer "
    "before saving the order."
)


def validate_customer_phone(customer):
    """Every order needs a customer phone (issue #630)."""
    if customer is not None and not is_valid_phone(
            customer.account_phone):
        raise serializers.ValidationError(CUSTOMER_PHONE_REQUIRED_MESSAGE)
    return customer


class SaleAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChartOfAccount
        fields = ['id', 'code', 'name', 'account_type']


class SaleTransactionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    transaction_no = serializers.CharField()
    transaction_type = serializers.CharField()
    status = serializers.CharField()
    reference = serializers.CharField(allow_null=True)


class SalePaymentMethodSerializer(serializers.ModelSerializer):
    default_account = SaleAccountSerializer(read_only=True)

    class Meta:
        model = PaymentMethod
        fields = [
            'id',
            'code',
            'name',
            'allow_account_override',
            'default_account_id',
            'default_account',
        ]


class SaleItemVariantSerializer(serializers.ModelSerializer):
    """The variant fields an order line needs, nothing more."""

    product = serializers.StringRelatedField()

    class Meta:
        model = ProductVariant
        fields = ['id', 'sku', 'name', 'color', 'size', 'product']
        read_only_fields = fields


class SaleItemSerializer(serializers.ModelSerializer):
    product_variant = SaleItemVariantSerializer(read_only=True)
    product_variant_id = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.all(),
        source='product_variant',
        write_only=True,
    )
    product_slug = serializers.CharField(
        source='product_variant.product.slug',
        read_only=True,
    )

    product_image = serializers.SerializerMethodField()

    class Meta:
        model = SaleItem
        fields = ['id', 'product_variant', 'product_variant_id',
                  'product_slug', 'product_image', 'quantity',
                  'unit_price', 'original_unit_price', 'campaign_name',
                  'line_total']
        read_only_fields = [
            'line_total', 'original_unit_price', 'campaign_name',
        ]

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_product_image(self, obj):
        return get_product_thumbnail_url(
            obj.product_variant.product, self.context.get('request'),
        )

    def validate(self, data):
        if data['quantity'] <= 0:
            raise serializers.ValidationError(
                {'quantity': 'Must be positive.'})
        if data['unit_price'] < 0:
            raise serializers.ValidationError(
                {'unit_price': 'Must be non-negative.'})
        return data


class SaleCreateSerializer(serializers.ModelSerializer):
    items = SaleItemSerializer(many=True)
    payment_method_id = serializers.PrimaryKeyRelatedField(
        queryset=PaymentMethod.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='payment_method',
        required=False,
        allow_null=True,
    )
    account_id = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='account',
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Sale
        fields = [
            'customer', 'payment_method_id', 'account_id', 'sale_date',
            'invoice_number', 'channel', 'discount_amount', 'tax_amount',
            'notes', 'items',
        ]

    def validate_customer(self, value):
        return validate_customer_phone(value)

    def validate(self, data):
        if not data.get('items'):
            raise serializers.ValidationError('At least one item is required.')
        variants = set()
        for item in data['items']:
            if item['product_variant'] in variants:
                raise serializers.ValidationError('Duplicate product variant.')
            variants.add(item['product_variant'])
        account = data.get('account')
        if account and account.account_type != AccountType.ASSET:
            raise serializers.ValidationError({
                'account_id': (
                    'Sale account must be an asset account.'
                )
            })
        return data


class SaleUpdateSerializer(serializers.ModelSerializer):
    items = SaleItemSerializer(many=True, required=False)
    status = serializers.ChoiceField(
        choices=SaleStatus.choices,
        required=False,
    )
    payment_method_id = serializers.PrimaryKeyRelatedField(
        queryset=PaymentMethod.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='payment_method',
        required=False,
        allow_null=True,
    )
    account_id = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='account',
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Sale
        fields = [
            'customer', 'payment_method_id', 'account_id', 'sale_date',
            'channel', 'discount_amount', 'tax_amount', 'notes', 'items',
            'status',
        ]

    def validate_customer(self, value):
        # Only a changed customer is checked, so an older order whose
        # customer has no phone can still have its status updated.
        if self.instance is not None and value == self.instance.customer:
            return value
        return validate_customer_phone(value)

    def validate(self, data):
        items = data.get('items')
        account = data.get('account', getattr(self.instance, 'account', None))
        if account and account.account_type != AccountType.ASSET:
            raise serializers.ValidationError({
                'account_id': 'Sale account must be an asset account.'
            })
        if items is None:
            return data

        variants = set()
        for item in items:
            if item['product_variant'] in variants:
                raise serializers.ValidationError('Duplicate product variant.')
            variants.add(item['product_variant'])
        return data


class SaleListSerializer(serializers.ModelSerializer):
    # A lean customer summary (no N+1 phone_verified lookup) and no nested
    # payment method/account/transaction objects: the list view doesn't
    # render them, only the detail view does (issue #452).
    customer = CustomerProfileListSerializer()
    item_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Sale
        fields = [
            'id', 'customer', 'sale_date', 'invoice_number', 'channel',
            'status', 'payment_status', 'total_amount', 'item_count',
        ]


class SaleStatusOptionSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class SaleDetailSerializer(serializers.ModelSerializer):
    customer = CustomerProfileDetailSerializer()
    items = SaleItemSerializer(many=True)
    allowed_next_statuses = serializers.SerializerMethodField()
    payment_method = SalePaymentMethodSerializer(read_only=True)
    account = SaleAccountSerializer(read_only=True)
    accounting_transaction = SaleTransactionSerializer(read_only=True)
    return_transaction = SaleTransactionSerializer(read_only=True)

    class Meta:
        model = Sale
        # Explicit, so internal fields (idempotency_key,
        # request_fingerprint, deleted_at, created_by, updated_by) are
        # never exposed.
        fields = [
            'id', 'invoice_number', 'sale_date', 'channel', 'status',
            'allowed_next_statuses', 'payment_status', 'customer',
            'items', 'subtotal_amount', 'discount_amount', 'tax_amount',
            'shipping_amount', 'total_amount', 'notes',
            'shipping_address_snapshot', 'billing_address_snapshot',
            'shipping_method_snapshot',
            'payment_method', 'account', 'accounting_transaction',
            'return_transaction', 'collection_transaction', 'is_active',
            'created_at', 'updated_at',
        ]

    @extend_schema_field(SaleStatusOptionSerializer(many=True))
    def get_allowed_next_statuses(self, obj):
        return [
            {'value': value, 'label': SaleStatus(value).label}
            for value in get_next_sale_statuses(obj.status)
        ]


class SaleChannelOptionSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class SaleChannelListSerializer(serializers.Serializer):
    default = serializers.CharField()
    channels = SaleChannelOptionSerializer(many=True)


class SaleStatusListSerializer(serializers.Serializer):
    default = serializers.CharField()
    statuses = SaleStatusOptionSerializer(many=True)
    transitions = serializers.DictField(
        child=serializers.ListField(
            child=serializers.ChoiceField(choices=SaleStatus.choices)
        )
    )


class SaleStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=SaleStatus.choices)
    payment_method_id = serializers.PrimaryKeyRelatedField(
        queryset=PaymentMethod.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='payment_method',
        required=False,
        allow_null=True,
    )
    account_id = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        ),
        source='account',
        required=False,
        allow_null=True,
    )

    def validate_account(self, value):
        if value and value.account_type != AccountType.ASSET:
            raise serializers.ValidationError(
                'Sale account must be an asset account.'
            )
        return value


class SaleCountSummarySerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = serializers.DictField(child=serializers.IntegerField())


class SaleAmountSummarySerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = serializers.DictField(
        child=serializers.DecimalField(max_digits=20, decimal_places=2)
    )


class SalePendingCountDataSerializer(serializers.Serializer):
    pending_orders = serializers.IntegerField()


class SalePendingCountSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SalePendingCountDataSerializer()


class SaleTrackingItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(
        source='product_variant.product.name', read_only=True
    )
    variant_name = serializers.CharField(
        source='product_variant.name', read_only=True, allow_null=True
    )
    sku = serializers.CharField(
        source='product_variant.sku', read_only=True
    )

    class Meta:
        model = SaleItem
        fields = [
            'product_name', 'variant_name', 'sku',
            'quantity', 'unit_price', 'line_total',
        ]


class SaleTrackingSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source='get_status_display', read_only=True
    )
    items = SaleTrackingItemSerializer(many=True, read_only=True)

    class Meta:
        model = Sale
        fields = [
            'invoice_number', 'sale_date', 'created_at',
            'status', 'status_label',
            'subtotal_amount', 'discount_amount', 'tax_amount',
            'shipping_amount', 'total_amount',
            'shipping_method_snapshot', 'items',
        ]


class SalePerformanceReportQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False, default=90, min_value=1, max_value=365
    )


class SalePerformancePeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SalePerformanceOverviewSerializer(serializers.Serializer):
    total_orders = serializers.IntegerField()
    total_revenue = serializers.DecimalField(max_digits=20, decimal_places=2)
    average_order_value = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    delivered_order_amount = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )


class SalePerformanceComparisonSerializer(serializers.Serializer):
    previous_period_orders = serializers.IntegerField()
    order_growth_percentage = serializers.FloatField(allow_null=True)
    previous_period_revenue = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    revenue_growth_percentage = serializers.FloatField(allow_null=True)


class SalePerformanceDailyTrendSerializer(serializers.Serializer):
    date = serializers.DateField()
    order_count = serializers.IntegerField()
    revenue = serializers.DecimalField(max_digits=20, decimal_places=2)


class SalePerformanceLastOrderSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    customer_name = serializers.CharField(allow_blank=True)
    customer_email = serializers.EmailField(allow_null=True)
    sale_date = serializers.DateField()
    created_at = serializers.DateTimeField()
    total_amount = serializers.DecimalField(max_digits=20, decimal_places=2)


class SalePerformanceReportDataSerializer(serializers.Serializer):
    period = SalePerformancePeriodSerializer()
    overview = SalePerformanceOverviewSerializer()
    comparison = SalePerformanceComparisonSerializer()
    daily_trend = SalePerformanceDailyTrendSerializer(many=True)
    today_orders = serializers.IntegerField()
    last_order = SalePerformanceLastOrderSerializer(allow_null=True)


class SalePerformanceReportSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SalePerformanceReportDataSerializer()


class RecentOrderItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    slug = serializers.SlugField()
    name = serializers.CharField()


class RecentOrderSerializer(serializers.Serializer):
    invoice_number = serializers.CharField(allow_null=True)
    customer_name = serializers.CharField(allow_blank=True)
    items = RecentOrderItemSerializer(many=True)
    status = serializers.CharField()
    total = serializers.DecimalField(max_digits=20, decimal_places=2)


class RecentOrdersSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = RecentOrderSerializer(many=True)


class SalesByCategoryQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False, default=90, min_value=1, max_value=365
    )


class SalesByCategoryPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SalesByCategoryRowSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    slug = serializers.CharField(allow_null=True)
    sales_amount = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    units_sold = serializers.IntegerField()


class SalesByCategoryDataSerializer(serializers.Serializer):
    period = SalesByCategoryPeriodSerializer()
    total_sales = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    categories = SalesByCategoryRowSerializer(many=True)


class SalesByCategoryReportSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SalesByCategoryDataSerializer()


class SalesByBrandQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False, default=90, min_value=1, max_value=365
    )


class SalesByBrandPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SalesByBrandRowSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    slug = serializers.CharField(allow_null=True)
    sales_amount = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    units_sold = serializers.IntegerField()


class SalesByBrandDataSerializer(serializers.Serializer):
    period = SalesByBrandPeriodSerializer()
    total_sales = serializers.DecimalField(
        max_digits=20, decimal_places=2
    )
    brands = SalesByBrandRowSerializer(many=True)


class SalesByBrandReportSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SalesByBrandDataSerializer()


class SalePeriodCountSerializer(serializers.Serializer):
    current = serializers.IntegerField()
    previous = serializers.IntegerField()
    growth_percentage = serializers.FloatField(allow_null=True)
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    previous_start_date = serializers.DateField()
    previous_end_date = serializers.DateField()


class SalePeriodCountsDataSerializer(serializers.Serializer):
    today = SalePeriodCountSerializer()
    week = SalePeriodCountSerializer()
    month = SalePeriodCountSerializer()


class SalePeriodCountsSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SalePeriodCountsDataSerializer()


class SaleMonthlyOrdersPeriodSerializer(serializers.Serializer):
    months = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SaleMonthlyOrdersTrendSerializer(serializers.Serializer):
    month = serializers.CharField()
    count = serializers.IntegerField()


class SaleMonthlyOrdersDataSerializer(serializers.Serializer):
    period = SaleMonthlyOrdersPeriodSerializer()
    monthly_trend = SaleMonthlyOrdersTrendSerializer(many=True)


class SaleMonthlyOrdersSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = SaleMonthlyOrdersDataSerializer()
