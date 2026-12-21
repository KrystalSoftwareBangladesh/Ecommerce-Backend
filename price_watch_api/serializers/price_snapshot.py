# price_watch_api/serializers/price_snapshot.py
from rest_framework import serializers

from price_watch_api.models import CompetitorPriceSnapshot


class CompetitorPriceSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompetitorPriceSnapshot
        fields = [
            'id', 'link', 'price', 'regular_price', 'currency', 'status',
            'http_status', 'error_message', 'fetched_at',
        ]
        read_only_fields = fields
