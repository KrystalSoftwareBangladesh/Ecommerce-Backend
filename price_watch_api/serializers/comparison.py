# price_watch_api/serializers/comparison.py
from rest_framework import serializers


class CompetitorPriceRowSerializer(serializers.Serializer):
    """
    One competitor's latest known price next to ours.

    The values are produced by
    ``price_watch_api.services.comparison`` - clients display the
    deltas as given and never recalculate them.
    """
    competitor_id = serializers.IntegerField()
    competitor = serializers.CharField()
    link_id = serializers.IntegerField()
    url = serializers.CharField()
    status = serializers.CharField(allow_null=True)
    price = serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True
    )
    regular_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True
    )
    currency = serializers.CharField()
    http_status = serializers.IntegerField(allow_null=True)
    fetched_at = serializers.DateTimeField(allow_null=True)
    is_stale = serializers.BooleanField()
    is_paused = serializers.BooleanField()
    delta = serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True
    )
    delta_percent = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True
    )


class ProductPriceComparisonSerializer(serializers.Serializer):
    """Our price next to every linked competitor (issue #808)."""
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    product_slug = serializers.CharField()
    our_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, allow_null=True
    )
    competitors = CompetitorPriceRowSerializer(many=True)


class RefreshQueuedSerializer(serializers.Serializer):
    """The queued-refresh action accepted the job."""
    link = serializers.IntegerField()
    status = serializers.CharField()
