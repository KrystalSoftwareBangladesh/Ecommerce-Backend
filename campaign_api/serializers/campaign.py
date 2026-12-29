# campaign_api/serializers/campaign.py
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from banner_api.models import Banner
from campaign_api.constants import CampaignPhase, SelectionKind, SkipReason
from campaign_api.models import Campaign, CampaignSelection
from campaign_api.models.campaign import campaign_phase
from category_api.models import Category
from cms_api.models import CmsPage
from cms_api.services.paths import published_snapshot, published_url_path
from product_api.models import Brand, Product
from product_api.models.product import DiscountType


class SelectionWriteSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=SelectionKind.choices)
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(is_active=True),
        required=False, allow_null=True,
    )
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(is_active=True),
        required=False, allow_null=True,
    )
    brand = serializers.PrimaryKeyRelatedField(
        queryset=Brand.objects.filter(is_active=True),
        required=False, allow_null=True,
    )
    include_descendants = serializers.BooleanField(default=True)
    override_type = serializers.ChoiceField(
        choices=DiscountType.choices, required=False, allow_blank=True,
        default='',
    )
    override_value = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, allow_null=True,
        default=None,
    )

    def validate(self, attrs):
        # With ``partial=True`` (PATCH) DRF skips missing nested fields
        # and their defaults, so nothing is assumed to be present.
        kind = attrs.get('kind')
        if kind is None:
            raise serializers.ValidationError({'kind': 'Required.'})
        attrs.setdefault('include_descendants', True)
        attrs.setdefault('override_type', '')
        attrs.setdefault('override_value', None)
        target = {
            SelectionKind.PRODUCT: 'product',
            SelectionKind.EXCLUDE_PRODUCT: 'product',
            SelectionKind.CATEGORY: 'category',
            SelectionKind.BRAND: 'brand',
        }[kind]
        for name in ('product', 'category', 'brand'):
            value = attrs.get(name)
            if name == target and value is None:
                raise serializers.ValidationError(
                    {name: f'Required for {kind}.'}
                )
            if name != target and value is not None:
                raise serializers.ValidationError(
                    {name: f'Not allowed for {kind}.'}
                )
        if bool(attrs.get('override_type')) != (
            attrs.get('override_value') is not None
        ):
            raise serializers.ValidationError(
                'An override needs both override_type and override_value.'
            )
        return attrs


class CampaignWriteSerializer(serializers.ModelSerializer):
    slug = serializers.SlugField(max_length=220, required=False)
    banners = serializers.PrimaryKeyRelatedField(
        many=True, required=False,
        queryset=Banner.objects.filter(is_active=True),
    )
    cms_page = serializers.PrimaryKeyRelatedField(
        required=False, allow_null=True,
        queryset=CmsPage.objects.filter(archived_at__isnull=True),
    )
    selections = SelectionWriteSerializer(many=True, required=False)

    class Meta:
        model = Campaign
        fields = [
            'name', 'slug', 'description', 'note', 'discount_type',
            'discount_value', 'start_at', 'end_at', 'banners', 'cms_page',
            'selections',
        ]

    def validate_selections(self, selections):
        seen = set()
        for item in selections:
            target = (
                item['kind'],
                (item.get('product') or item.get('category')
                 or item.get('brand')).pk,
            )
            if target in seen:
                raise serializers.ValidationError(
                    'The same item is selected twice.'
                )
            seen.add(target)
        return selections


class SelectionReadSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(
        source='product.name', read_only=True, default=None,
    )
    category_name = serializers.CharField(
        source='category.name', read_only=True, default=None,
    )
    brand_name = serializers.CharField(
        source='brand.name', read_only=True, default=None,
    )

    class Meta:
        model = CampaignSelection
        fields = [
            'id', 'kind', 'product', 'product_name', 'category',
            'category_name', 'brand', 'brand_name', 'include_descendants',
            'override_type', 'override_value',
        ]


class _PhaseMixin:
    @extend_schema_field(serializers.ChoiceField(
        choices=CampaignPhase.choices))
    def get_phase(self, campaign):
        return campaign_phase(campaign, self.context.get('now'))


class CampaignListSerializer(_PhaseMixin, serializers.ModelSerializer):
    phase = serializers.SerializerMethodField()
    product_count = serializers.IntegerField(
        read_only=True,
        help_text='Every product the selection matched and stored.',
    )
    discounted_count = serializers.IntegerField(
        read_only=True,
        help_text='How many of those the campaign actually discounts: '
                  'not upcoming, not out of stock, and a price it lowers.',
    )

    class Meta:
        model = Campaign
        fields = [
            'id', 'name', 'slug', 'state', 'phase', 'start_at', 'end_at',
            'discount_type', 'discount_value', 'product_count',
            'discounted_count',
            'created_at', 'updated_at',
        ]


class CampaignBannerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Banner
        fields = ['id', 'title', 'placement']


class CampaignPageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CmsPage
        fields = ['id', 'title', 'slug']


class CampaignDetailSerializer(CampaignListSerializer):
    banners = serializers.SerializerMethodField()
    cms_page = CampaignPageSerializer(read_only=True)
    selections = SelectionReadSerializer(many=True, read_only=True)

    @extend_schema_field(CampaignBannerSerializer(many=True))
    def get_banners(self, campaign):
        """The linked banners that still exist (a deleted one is not shown)."""
        return CampaignBannerSerializer(
            [b for b in campaign.banners.all() if b.is_active], many=True,
        ).data

    class Meta(CampaignListSerializer.Meta):
        fields = CampaignListSerializer.Meta.fields + [
            'description', 'note', 'banners', 'cms_page', 'selections',
            'published_at', 'published_by', 'cancelled_at', 'cancelled_by',
        ]


class SkippedProductSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    reason = serializers.ChoiceField(choices=SkipReason.choices)
    campaign_id = serializers.IntegerField(allow_null=True)
    campaign_name = serializers.CharField(allow_blank=True)


class CampaignPreviewSerializer(serializers.Serializer):
    matched_count = serializers.IntegerField()
    discounted_count = serializers.IntegerField()
    skipped_count = serializers.IntegerField()
    skipped = SkippedProductSerializer(many=True)
    dates_checked = serializers.BooleanField(
        help_text='False when the campaign has no dates yet, so overlaps '
                  'with other campaigns could not be checked.',
    )


class CampaignUpdateResultSerializer(CampaignDetailSerializer):
    left_out = SkippedProductSerializer(many=True)

    class Meta(CampaignDetailSerializer.Meta):
        fields = CampaignDetailSerializer.Meta.fields + ['left_out']


class CampaignPublishRequestSerializer(serializers.Serializer):
    start_now = serializers.BooleanField(
        required=False, default=False,
        help_text='Start at the moment of publishing instead of start_at.',
    )


class CampaignPublishResultSerializer(serializers.Serializer):
    campaign = CampaignDetailSerializer()
    product_count = serializers.IntegerField()
    discounted_count = serializers.IntegerField()
    left_out = SkippedProductSerializer(many=True)


class CampaignPublicListSerializer(serializers.ModelSerializer):
    ends_at = serializers.DateTimeField(source='end_at')

    class Meta:
        model = Campaign
        fields = ['id', 'name', 'slug', 'start_at', 'ends_at']


class CampaignPublicDetailSerializer(CampaignPublicListSerializer):
    cms_page = serializers.SerializerMethodField()
    banner_ids = serializers.SerializerMethodField()
    server_time = serializers.SerializerMethodField()

    class Meta(CampaignPublicListSerializer.Meta):
        fields = CampaignPublicListSerializer.Meta.fields + [
            'description', 'discount_type', 'discount_value', 'cms_page',
            'banner_ids', 'server_time',
        ]

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_cms_page(self, campaign):
        page = campaign.cms_page
        if page is None or not page.live or page.archived_at is not None:
            return None
        published = published_snapshot(page)
        return {
            'id': page.pk,
            'title': published.title,
            'slug': published.slug,
            'path': published_url_path(page),
        }

    @extend_schema_field(serializers.ListField(
        child=serializers.IntegerField()))
    def get_banner_ids(self, campaign):
        return [banner.pk for banner in campaign.banners.all()
                if banner.is_active]

    @extend_schema_field(serializers.DateTimeField())
    def get_server_time(self, campaign):
        return timezone.now()
