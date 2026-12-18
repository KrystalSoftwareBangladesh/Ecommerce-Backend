# sms_api/serializers/sms_campaign.py
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from EcommerceBackend.core.serializers.fields import PhoneField

from customer_api.models import CustomerProfile

from sms_api.constants import AudienceType
from sms_api.models import SmsCampaign, SmsContactList, SmsTemplate
from sms_api.services import campaign as campaign_service
from sms_api.services import campaign_health
from sms_api.services import templates


class SmsCampaignSerializer(serializers.ModelSerializer):
    template = serializers.PrimaryKeyRelatedField(
        queryset=SmsTemplate.objects.filter(is_active=True),
        required=False,
        allow_null=True,
    )
    message = serializers.CharField(required=False)
    customers = serializers.PrimaryKeyRelatedField(
        queryset=CustomerProfile.objects.filter(is_active=True),
        many=True,
        required=False,
    )
    contact_lists = serializers.PrimaryKeyRelatedField(
        queryset=SmsContactList.objects.filter(is_active=True),
        many=True,
        required=False,
    )
    progress = serializers.SerializerMethodField()
    size = serializers.SerializerMethodField()
    stalled = serializers.SerializerMethodField()
    overdue_seconds = serializers.SerializerMethodField()

    class Meta:
        model = SmsCampaign
        fields = [
            "id", "name", "template", "message", "sender_type",
            "audience_type", "customers", "contact_lists", "status",
            "scheduled_at", "started_at", "finished_at",
            "total_recipients", "skipped", "progress",
            "size", "stalled", "overdue_seconds", "created_by",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "status", "scheduled_at", "started_at", "finished_at",
            "total_recipients", "skipped", "created_by", "created_at",
            "updated_at",
        ]

    @extend_schema_field(serializers.DictField())
    def get_progress(self, obj):
        row = obj
        if not hasattr(obj, "n_pending"):
            row = campaign_service.with_progress(
                SmsCampaign.objects.filter(pk=obj.pk)).first()
        return {
            "pending": row.n_pending,
            "in_progress": row.n_in_progress,
            "sent": row.n_sent,
            "failed": row.n_failed,
            "skipped": row.n_skipped,
            "cancelled": row.n_cancelled,
        }

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_overdue_seconds(self, obj):
        """How late the dispatcher is for this campaign, or null."""
        return campaign_health.overdue_seconds(obj)

    @extend_schema_field(serializers.BooleanField())
    def get_stalled(self, obj):
        """True when Beat/the worker looks stopped for this campaign."""
        return campaign_health.overdue_seconds(obj) is not None

    @extend_schema_field(serializers.DictField())
    def get_size(self, obj):
        """SMS size of the message for a customer without a name."""
        return templates.describe_sms(templates.render_message(obj.message))

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("The name cannot be empty.")
        return value

    def validate(self, attrs):
        instance = self.instance
        if instance is not None \
                and instance.status not in campaign_service.EDITABLE_STATUSES:
            raise serializers.ValidationError(
                "Only a draft or scheduled campaign can be edited.")
        template = attrs.get("template")
        if "message" not in attrs:
            if template is not None:
                attrs["message"] = template.body
            elif instance is None:
                raise serializers.ValidationError(
                    {"message": ["Write a message or choose a template."]})
        if "message" in attrs:
            attrs["message"] = templates.validate_template_body(
                attrs["message"])
        audience = attrs.get(
            "audience_type",
            instance.audience_type if instance else AudienceType.ALL)
        lists = attrs.get(
            "contact_lists",
            list(instance.contact_lists.all()) if instance else [])
        if audience == AudienceType.SELECTED:
            customers = attrs.get(
                "customers",
                list(instance.customers.all()) if instance else [])
            if not customers:
                raise serializers.ValidationError(
                    {"customers": ["Choose at least one customer."]})
        else:
            attrs["customers"] = []
            if audience == AudienceType.NONE and not lists:
                raise serializers.ValidationError({
                    "contact_lists": ["Choose at least one imported list."]
                })
        return attrs

    def create(self, validated_data):
        customers = validated_data.pop("customers", [])
        lists = validated_data.pop("contact_lists", [])
        campaign = super().create(validated_data)
        campaign.customers.set(customers)
        campaign.contact_lists.set(lists)
        return campaign

    def update(self, instance, validated_data):
        customers = validated_data.pop("customers", None)
        lists = validated_data.pop("contact_lists", None)
        campaign = super().update(instance, validated_data)
        if customers is not None:
            campaign.customers.set(customers)
        if lists is not None:
            campaign.contact_lists.set(lists)
        return campaign


class SmsCampaignPreviewSerializer(serializers.Serializer):
    recipients = serializers.IntegerField()
    from_customers = serializers.IntegerField()
    from_lists = serializers.IntegerField()
    skipped = serializers.DictField(child=serializers.IntegerField())
    skipped_total = serializers.IntegerField()
    total_parts = serializers.IntegerField()
    samples = serializers.ListField(child=serializers.DictField())
    warnings = serializers.ListField(child=serializers.CharField())


class SmsCampaignSendSerializer(serializers.Serializer):
    scheduled_at = serializers.DateTimeField(
        required=False,
        allow_null=True,
        help_text=(
            "Omit to send now. A time without an offset is read in the "
            "campaign timezone (SMS_CAMPAIGN_TIMEZONE_SETTINGS)."),
    )


class SmsCampaignTestSendSerializer(serializers.Serializer):
    phone = PhoneField()
