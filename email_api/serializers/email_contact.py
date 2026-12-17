# email_api/serializers/email_contact.py
from rest_framework import serializers

from email_api.models import EmailDoNotMessage


class EmailDoNotMessageSerializer(serializers.ModelSerializer):
    """Validation and the duplicate check live in `add_do_not_email`."""

    class Meta:
        model = EmailDoNotMessage
        fields = ["id", "email", "note", "created_by", "created_at"]
        read_only_fields = ["id", "created_by", "created_at"]
        extra_kwargs = {"email": {"validators": []}}


class EmailDoNotMessageSummarySerializer(serializers.Serializer):
    blocked = serializers.IntegerField()
    customers_opted_out = serializers.IntegerField()
