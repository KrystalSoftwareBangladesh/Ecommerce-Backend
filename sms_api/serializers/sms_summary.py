# sms_api/serializers/sms_summary.py
"""Response shapes of the summary endpoints (issue #764); read-only."""
from rest_framework import serializers


class SmsMessageSummarySerializer(serializers.Serializer):
    period = serializers.CharField()
    total = serializers.IntegerField()
    pending = serializers.IntegerField()
    processing = serializers.IntegerField()
    in_progress = serializers.IntegerField(
        help_text="Pending plus processing.")
    sent = serializers.IntegerField()
    failed = serializers.IntegerField()
    failure_rate = serializers.FloatField(
        allow_null=True,
        help_text="Failed / (sent + failed) in percent; null when none "
                  "has finished.",
    )


class SmsCampaignMessagesSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    sent = serializers.IntegerField()
    failed = serializers.IntegerField()
    failure_rate = serializers.FloatField(allow_null=True)


class SmsCampaignSummarySerializer(serializers.Serializer):
    period = serializers.CharField()
    total = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())
    next_scheduled_at = serializers.DateTimeField(allow_null=True)
    stalled = serializers.IntegerField(
        help_text="Campaigns whose dispatcher is overdue (Beat or the "
                  "worker is probably stopped).")
    messages = SmsCampaignMessagesSerializer()


class SmsContactListSummarySerializer(serializers.Serializer):
    lists = serializers.IntegerField()
    contacts = serializers.IntegerField(
        help_text="Imported numbers in the active lists.")


class SmsDoNotMessageSummarySerializer(serializers.Serializer):
    blocked = serializers.IntegerField(
        help_text="Numbers on the do-not-message list.")
    customers_opted_out = serializers.IntegerField(
        help_text="Active customers who opted out of promotional SMS.")
