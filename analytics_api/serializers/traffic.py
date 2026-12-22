# analytics_api/serializers/traffic.py
from rest_framework import serializers


class TrafficReportQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False,
        default=30,
        min_value=1,
        max_value=365,
    )


class TrafficPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class TrafficChannelSerializer(serializers.Serializer):
    channel = serializers.CharField()
    sessions = serializers.IntegerField()


class TrafficCountrySerializer(serializers.Serializer):
    country = serializers.CharField()
    sessions = serializers.IntegerField()


class TrafficReportDataSerializer(serializers.Serializer):
    # False when GA4_PROPERTY_ID_SETTINGS / GA4_CREDENTIALS_PATH_SETTINGS
    # are not set for this deployment, or when the GA4 API call itself
    # failed (see `error`). The frontend shows a plain "not connected"
    # state rather than treating this as a generic error.
    configured = serializers.BooleanField()
    error = serializers.CharField(allow_null=True, required=False)
    period = TrafficPeriodSerializer()
    total_sessions = serializers.IntegerField()
    conversion_rate = serializers.FloatField()
    channels = TrafficChannelSerializer(many=True)
    countries = TrafficCountrySerializer(many=True)


class TrafficReportSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    data = TrafficReportDataSerializer()
