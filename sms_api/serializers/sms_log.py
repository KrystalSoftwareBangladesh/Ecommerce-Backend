# sms_api/serializers/sms_log.py
from rest_framework import serializers

from EcommerceBackend.core.serializers.fields import PhoneField

from sms_api.constants import SenderType
from sms_api.models import SmsLog
from sms_api.services.sms import sms_sender_label


MAX_TEST_MESSAGE_LENGTH = 480


class SmsLogSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )
    created_by_name = serializers.CharField(
        source="created_by.full_name",
        read_only=True,
        default=None,
    )

    class Meta:
        model = SmsLog
        fields = [
            "id",
            "sms_type",
            "status",
            "status_label",
            "recipient",
            "message",
            "sender_type",
            "provider",
            "provider_message_id",
            "provider_status",
            "provider_response",
            "delivery_report",
            "delivery_checked_at",
            "error_message",
            "sent_at",
            "related_user",
            "campaign",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # A message carrying a secret (a verification code) is never
        # shown, even while it is still waiting to be sent.
        redacted = instance.metadata.get("redacted_message")
        if redacted:
            data["message"] = redacted
        return data


class SendTestSmsSerializer(serializers.Serializer):
    phone = PhoneField()
    message = serializers.CharField(
        required=False,
        max_length=MAX_TEST_MESSAGE_LENGTH,
        help_text="Defaults to a short test message.",
    )
    sender_type = serializers.ChoiceField(
        choices=SenderType.choices,
        required=False,
        default=SenderType.MASKED,
        help_text="Masked (default) or non-masked.",
    )

    def validate_message(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A message is required.")
        return value

    def validate(self, attrs):
        attrs.setdefault(
            "message",
            f"Test message from {sms_sender_label()}.",
        )
        return attrs
