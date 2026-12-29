# product_api/serializers/campaign_summary.py
from rest_framework import serializers


class CampaignSummarySerializer(serializers.Serializer):
    """The campaign shown on a product (read-only, from the model)."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    slug = serializers.CharField()
    start_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField(source='end_at')
