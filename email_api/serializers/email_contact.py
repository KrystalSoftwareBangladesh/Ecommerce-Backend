# email_api/serializers/email_contact.py
from rest_framework import serializers

from email_api.models import EmailContact, EmailContactList, EmailDoNotMessage
from email_api.services import contacts as contact_service


class EmailContactListSerializer(serializers.ModelSerializer):
    contact_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = EmailContactList
        fields = [
            "id", "name", "source", "consent_confirmed", "contact_count",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = fields


class EmailContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailContact
        fields = ["id", "email", "name"]
        read_only_fields = fields


class _ImportSourceMixin(serializers.Serializer):
    """The addresses to import: an uploaded CSV/.xlsx file or pasted text."""

    file = serializers.FileField(required=False)
    text = serializers.CharField(
        required=False, allow_blank=True, trim_whitespace=False)

    def validate(self, attrs):
        upload, text = attrs.pop("file", None), attrs.pop("text", "")
        if upload is not None and (text or "").strip():
            raise serializers.ValidationError(
                "Send either a file or pasted text, not both.")
        if upload is not None:
            attrs["text"] = contact_service.decode_upload(upload.read())
        elif (text or "").strip():
            attrs["text"] = text
        else:
            raise serializers.ValidationError(
                {"file": ["Add a file or paste some email addresses."]})
        return attrs


class EmailContactImportPreviewSerializer(_ImportSourceMixin):
    pass


class EmailContactImportSerializer(_ImportSourceMixin):
    consent_confirmed = serializers.BooleanField()


class EmailContactListCreateSerializer(EmailContactImportSerializer):
    name = serializers.CharField(max_length=120)
    source = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default="")

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("The name cannot be empty.")
        if EmailContactList.objects.filter(name__iexact=value).exists():
            raise serializers.ValidationError(
                "A list with this name already exists.")
        return value


class EmailContactImportReportSerializer(serializers.Serializer):
    total_rows = serializers.IntegerField()
    valid = serializers.IntegerField()
    to_add = serializers.IntegerField()
    duplicates_in_file = serializers.IntegerField()
    already_in_list = serializers.IntegerField()
    do_not_message = serializers.IntegerField()
    already_customers = serializers.IntegerField()
    invalid = serializers.IntegerField()
    invalid_rows = serializers.ListField(child=serializers.DictField())
    samples = serializers.ListField(child=serializers.DictField())


class EmailContactListSummarySerializer(serializers.Serializer):
    lists = serializers.IntegerField()
    contacts = serializers.IntegerField()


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
