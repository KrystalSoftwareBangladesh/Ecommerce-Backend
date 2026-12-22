# sms_api/serializers/sms_contact.py
from rest_framework import serializers

from sms_api.models import SmsContact, SmsContactList, SmsDoNotMessage
from sms_api.services import contacts as contact_service


class SmsContactListSerializer(serializers.ModelSerializer):
    contact_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = SmsContactList
        fields = [
            "id", "name", "source", "consent_confirmed", "contact_count",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = fields


class SmsContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = SmsContact
        fields = [
            "id", "phone", "name", "consent_source",
            "consent_confirmed_by", "consent_confirmed_at",
        ]
        read_only_fields = fields


class _ImportSourceMixin(serializers.Serializer):
    """The numbers to import: an uploaded CSV/.xlsx file or pasted text."""

    file = serializers.FileField(required=False)
    text = serializers.CharField(
        required=False, allow_blank=True, trim_whitespace=False)
    add_leading_zero = serializers.BooleanField(
        required=False, default=False,
        help_text=(
            "Retry a number that is invalid as written with the leading 0 "
            "a spreadsheet may have removed."))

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
                {"file": ["Add a file or paste some phone numbers."]})
        return attrs


class SmsContactImportPreviewSerializer(_ImportSourceMixin):
    pass


class SmsContactImportSerializer(_ImportSourceMixin):
    consent_confirmed = serializers.BooleanField()


class SmsContactAppendSerializer(SmsContactImportSerializer):
    source = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default="",
        help_text=(
            "Where these numbers came from; recorded as the consent source "
            "of the added contacts. Defaults to the list's own source."))


class SmsContactListCreateSerializer(SmsContactImportSerializer):
    name = serializers.CharField(max_length=120)
    source = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default="")

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("The name cannot be empty.")
        if SmsContactList.objects.filter(name__iexact=value).exists():
            raise serializers.ValidationError(
                "A list with this name already exists.")
        return value


class SmsContactImportReportSerializer(serializers.Serializer):
    total_rows = serializers.IntegerField()
    valid = serializers.IntegerField()
    to_add = serializers.IntegerField()
    duplicates_in_file = serializers.IntegerField()
    leading_zero_added = serializers.IntegerField()
    already_in_list = serializers.IntegerField()
    do_not_message = serializers.IntegerField()
    already_customers = serializers.IntegerField()
    invalid = serializers.IntegerField()
    invalid_rows = serializers.ListField(child=serializers.DictField())
    samples = serializers.ListField(child=serializers.DictField())


class SmsDoNotMessageSerializer(serializers.ModelSerializer):
    """Validation and the duplicate check live in `add_do_not_message`."""

    class Meta:
        model = SmsDoNotMessage
        fields = ["id", "phone", "note", "created_by", "created_at"]
        read_only_fields = ["id", "created_by", "created_at"]
        extra_kwargs = {"phone": {"validators": []}}
