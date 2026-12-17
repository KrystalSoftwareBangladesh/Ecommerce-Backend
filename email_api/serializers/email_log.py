# email_api/serializers/email_log.py
from rest_framework import serializers

from email_api.models.email_log import EmailLog


class EmailLogSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_status_display", read_only=True)
    email_type_label = serializers.CharField(
        source="get_email_type_display", read_only=True)

    class Meta:
        model = EmailLog
        fields = [
            "id",
            "email_type",
            "email_type_label",
            "status",
            "status_label",
            "recipient",
            "sender",
            "subject",
            "provider",
            "provider_message_id",
            "error_message",
            "sent_at",
            "related_user",
            "campaign",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SendTestEmailSerializer(serializers.Serializer):
    recipient = serializers.EmailField()
    subject = serializers.CharField(
        required=False,
        max_length=255,
        help_text="Defaults to a short test subject.",
    )
    body = serializers.CharField(
        required=False,
        help_text="Defaults to a short test message.",
    )

    def validate_subject(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A subject is required.")
        return value

    def validate_body(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A message is required.")
        return value


class EmailMessageSummarySerializer(serializers.Serializer):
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
                  "has finished.")


class EmailCampaignMessagesSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    sent = serializers.IntegerField()
    failed = serializers.IntegerField()
    failure_rate = serializers.FloatField(allow_null=True)


class EmailCampaignSummarySerializer(serializers.Serializer):
    period = serializers.CharField()
    total = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())
    next_scheduled_at = serializers.DateTimeField(allow_null=True)
    stalled = serializers.IntegerField(
        help_text="Campaigns whose dispatcher is overdue (Beat or the "
                  "worker is probably stopped).")
    messages = EmailCampaignMessagesSerializer()
