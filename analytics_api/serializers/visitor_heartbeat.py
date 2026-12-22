# analytics_api/serializers/visitor_heartbeat.py
from rest_framework import serializers


class VisitorHeartbeatSerializer(serializers.Serializer):
    session_id = serializers.CharField(max_length=64, min_length=1)


class LiveVisitorsDataSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    as_of = serializers.DateTimeField()


class LiveVisitorsSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    data = LiveVisitorsDataSerializer()
