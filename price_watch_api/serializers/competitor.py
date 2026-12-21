# price_watch_api/serializers/competitor.py
from rest_framework import serializers

from price_watch_api.models import Competitor


class CompetitorListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competitor
        fields = [
            'id', 'name', 'website', 'fetcher_type', 'is_active',
        ]


class CompetitorDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competitor
        fields = [
            'id', 'name', 'website', 'fetcher_type', 'price_selector',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']


class CompetitorCreateUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competitor
        fields = [
            'id', 'name', 'website', 'fetcher_type', 'price_selector',
            'is_active',
        ]
        extra_kwargs = {
            'id': {'read_only': True},
        }

    def validate_name(self, value):
        qs = Competitor.objects.filter(
            name__iexact=value, deleted_at__isnull=True
        )
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "A competitor with this name already exists."
            )
        return value
