# sms_api/serializers/sms_template.py
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from sms_api.models import SmsTemplate
from sms_api.services import templates


class SmsTemplateSerializer(serializers.ModelSerializer):
    size = serializers.SerializerMethodField()

    class Meta:
        model = SmsTemplate
        fields = [
            "id", "name", "body", "size",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["created_by", "created_at", "updated_at"]

    @extend_schema_field(serializers.DictField())
    def get_size(self, obj):
        """SMS size of the body rendered for a customer without a name."""
        return templates.describe_sms(
            templates.render_message(obj.body))

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("The name cannot be empty.")
        taken = SmsTemplate.objects.filter(name__iexact=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError(
                "A template with this name already exists.")
        return value

    def validate_body(self, value):
        return templates.validate_template_body(value)


class SmsTemplatePreviewRequestSerializer(serializers.Serializer):
    body = serializers.CharField()
    first_name = serializers.CharField(required=False, allow_blank=True)
    full_name = serializers.CharField(required=False, allow_blank=True)

    def validate_body(self, value):
        return templates.validate_template_body(value)


class SmsTemplatePreviewSerializer(serializers.Serializer):
    message = serializers.CharField()
    characters = serializers.IntegerField()
    encoding = serializers.CharField()
    parts = serializers.IntegerField()
