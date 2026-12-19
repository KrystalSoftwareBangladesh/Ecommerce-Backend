# price_watch_api/serializers/competitor_link.py
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from price_watch_api.models import (
    Competitor,
    CompetitorProductLink,
)
from product_api.models import Product

from .competitor import CompetitorListSerializer
from .price_snapshot import CompetitorPriceSnapshotSerializer


class LinkProductSerializer(serializers.ModelSerializer):
    """Minimal product summary for link rows."""

    class Meta:
        model = Product
        fields = ['id', 'name', 'slug']


class CompetitorProductLinkListSerializer(serializers.ModelSerializer):
    product = LinkProductSerializer(read_only=True)
    competitor = CompetitorListSerializer(read_only=True)
    latest_snapshot = serializers.SerializerMethodField()

    class Meta:
        model = CompetitorProductLink
        fields = [
            'id', 'product', 'competitor', 'url', 'is_active',
            'latest_snapshot', 'created_at',
        ]

    @extend_schema_field(CompetitorPriceSnapshotSerializer(allow_null=True))
    def get_latest_snapshot(self, obj):
        snapshots = obj.price_snapshots.all()
        if not snapshots:
            return None
        return CompetitorPriceSnapshotSerializer(snapshots[0]).data


class CompetitorProductLinkDetailSerializer(
    CompetitorProductLinkListSerializer
):
    class Meta(CompetitorProductLinkListSerializer.Meta):
        fields = CompetitorProductLinkListSerializer.Meta.fields + [
            'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']


class CompetitorProductLinkCreateUpdateSerializer(serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(
            is_active=True, deleted_at__isnull=True
        )
    )
    competitor = serializers.PrimaryKeyRelatedField(
        queryset=Competitor.objects.filter(
            is_active=True, deleted_at__isnull=True
        )
    )

    class Meta:
        model = CompetitorProductLink
        fields = ['id', 'product', 'competitor', 'url', 'is_active']
        extra_kwargs = {
            'id': {'read_only': True},
        }

    def validate_url(self, value):
        if not value.lower().startswith(('http://', 'https://')):
            raise serializers.ValidationError(
                "The competitor product URL must start with "
                "http:// or https://."
            )
        return value

    def validate(self, attrs):
        product = attrs.get('product') or getattr(
            self.instance, 'product', None
        )
        competitor = attrs.get('competitor') or getattr(
            self.instance, 'competitor', None
        )
        if product and competitor:
            existing = CompetitorProductLink.objects.filter(
                product=product,
                competitor=competitor,
                is_active=True,
                deleted_at__isnull=True,
            )
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError(
                    "This product already has an active link for this "
                    "competitor."
                )
        return attrs
