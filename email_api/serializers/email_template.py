# email_api/serializers/email_template.py
from rest_framework import serializers

from email_api.models import EmailTemplate
from email_api.services import templates


class EmailTemplateSerializer(serializers.ModelSerializer):

    class Meta:
        model = EmailTemplate
        fields = [
            "id", "name", "subject", "body",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["created_by", "created_at", "updated_at"]

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("The name cannot be empty.")
        taken = EmailTemplate.objects.filter(name__iexact=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError(
                "A template with this name already exists.")
        return value

    def validate_subject(self, value):
        return templates.validate_template_subject(value)

    def validate_body(self, value):
        return templates.validate_template_body(value)


class EmailTemplatePreviewRequestSerializer(serializers.Serializer):
    subject = serializers.CharField()
    body = serializers.CharField()
    first_name = serializers.CharField(required=False, allow_blank=True)
    full_name = serializers.CharField(required=False, allow_blank=True)

    def validate_subject(self, value):
        return templates.validate_template_subject(value)

    def validate_body(self, value):
        return templates.validate_template_body(value)


class EmailTemplatePreviewSerializer(serializers.Serializer):
    subject = serializers.CharField()
    body = serializers.CharField()
