from django.contrib.auth import get_user_model

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

import uuid

from EcommerceBackend.core.serializers.fields import PhoneField

from customer_api.models import CustomerProfile
from customer_api.models.customer import SmsMarketingChangedBy
from customer_api.services.sms_preferences import set_sms_marketing_opt_out
from sms_api.services.phone_verification import is_phone_verified

User = get_user_model()


class CustomerProfileCreateSerializer(serializers.ModelSerializer):
    first_name = serializers.CharField(required=True, write_only=True)
    last_name = serializers.CharField(
        required=False, default="", write_only=True)
    middle_name = serializers.CharField(
        required=False, default="", write_only=True)
    email = serializers.EmailField(
        required=False, allow_blank=True, write_only=True)
    phone = PhoneField()

    class Meta:
        model = CustomerProfile
        fields = [
            "first_name", "middle_name", "last_name",
            "email", "phone", "facebook_profile_url",
            "customer_type", "notes",
        ]

    def validate_email(self, value):
        if not value:
            return value
        value = value.strip().lower()

        if value and User.objects.filter(email=value).exists():
            raise serializers.ValidationError(
                "A user with this email already exists.")

        return value

    def create(self, validated_data):
        first_name = validated_data.pop("first_name")
        middle_name = validated_data.pop("middle_name", None)
        last_name = validated_data.pop("last_name", None)
        email = validated_data.pop("email", None)

        user = User.objects.create(
            username=email if email else str(uuid.uuid4()),
            email=email,
            first_name=first_name,
            middle_name=middle_name,
            last_name=last_name,
        )
        user.set_unusable_password()
        user.save()

        profile = CustomerProfile.objects.create(user=user, **validated_data)
        return profile


class CustomerProfileUpdateSerializer(serializers.ModelSerializer):
    """
    Staff edit (`change_customerprofile`). `customer_type` is fixed after
    creation, so it is not accepted here; unknown fields are ignored.
    """

    first_name = serializers.CharField(
        source="user.first_name", required=False)
    middle_name = serializers.CharField(
        source="user.middle_name", required=False)
    last_name = serializers.CharField(source="user.last_name", required=False)
    # Optional on a partial update, but never cleared.
    phone = PhoneField(required=False)
    sms_marketing_opt_out = serializers.BooleanField(required=False)

    class Meta:
        model = CustomerProfile
        fields = [
            "first_name", "middle_name", "last_name",
            "phone", "facebook_profile_url", "notes",
            "sms_marketing_opt_out",
        ]

    def update(self, instance, validated_data):
        user_data = validated_data.pop("user", {})
        opt_out = validated_data.pop("sms_marketing_opt_out", None)
        for attr, value in user_data.items():
            setattr(instance.user, attr, value)
        instance.user.save()

        instance = super().update(instance, validated_data)
        if opt_out is not None:
            set_sms_marketing_opt_out(
                instance, opt_out, SmsMarketingChangedBy.STAFF)
        return instance


class CustomerProfileSelfUpdateSerializer(CustomerProfileUpdateSerializer):
    """
    A customer editing their own profile: name and Facebook URL only
    (issue #694). The phone, the staff note and the customer type are
    ignored if sent: a phone is changed by staff.
    """

    class Meta(CustomerProfileUpdateSerializer.Meta):
        fields = [
            "first_name", "middle_name", "last_name",
            "facebook_profile_url",
        ]


class CustomerSmsPreferencesSerializer(serializers.ModelSerializer):
    """
    A customer's own promotional SMS preference
    (`/api/v1/customers/me/sms-preferences/`).
    """

    class Meta:
        model = CustomerProfile
        fields = [
            "sms_marketing_opt_out", "sms_marketing_changed_at",
            "sms_marketing_changed_by",
        ]
        read_only_fields = [
            "sms_marketing_changed_at", "sms_marketing_changed_by",
        ]

    def update(self, instance, validated_data):
        if "sms_marketing_opt_out" in validated_data:
            set_sms_marketing_opt_out(
                instance, validated_data["sms_marketing_opt_out"],
                SmsMarketingChangedBy.CUSTOMER)
        return instance


class CustomerPhoneChangeSerializer(serializers.Serializer):
    """Body of ``PATCH /api/v1/customers/{id}/phone/``."""

    phone = serializers.CharField(
        max_length=32,
        help_text=(
            "The new phone in the stored form, e.g. +8801712345678. "
            "Separators are removed. It cannot be blank."),
    )


class CustomerProfileListSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    date_joined = serializers.DateTimeField(
        source="user.date_joined", read_only=True)

    class Meta:
        model = CustomerProfile
        fields = ["id", "full_name", "email", "phone",
                  "facebook_profile_url", "customer_type", "created_at",
                  "date_joined"]


class CustomerProfileDetailSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(
        source="user.first_name", read_only=True)
    middle_name = serializers.CharField(
        source="user.middle_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    phone_verified = serializers.SerializerMethodField()
    # The account behind the profile, e.g. to read its phone verification
    # history (`/api/v1/phone-verifications/?user=<id>`).
    user_id = serializers.IntegerField(read_only=True)
    # When the account registered (`User.date_joined`), shown as "Member
    # since". `created_at` is the profile row's own creation time.
    date_joined = serializers.DateTimeField(
        source="user.date_joined", read_only=True)

    @extend_schema_field(serializers.BooleanField())
    def get_phone_verified(self, obj):
        # Verification belongs to User.phone, not the profile's own phone.
        return is_phone_verified(obj.user)

    class Meta:
        model = CustomerProfile
        fields = [
            "id", "user_id", "full_name", "email", "first_name",
            "middle_name", "last_name", "phone", "phone_verified", "role",
            "facebook_profile_url",
            "customer_type", "notes", "is_active", "created_at",
            "date_joined", "updated_at", "sms_marketing_opt_out",
            "sms_marketing_changed_at", "sms_marketing_changed_by",
        ]


class CustomerSignupReportQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(
        required=False, default=90, min_value=1, max_value=365
    )


class CustomerSignupPeriodSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class CustomerSignupDailyTrendSerializer(serializers.Serializer):
    date = serializers.DateField()
    count = serializers.IntegerField()


class CustomerSignupReportDataSerializer(serializers.Serializer):
    period = CustomerSignupPeriodSerializer()
    daily_trend = CustomerSignupDailyTrendSerializer(many=True)


class CustomerSignupReportSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = CustomerSignupReportDataSerializer()


class CustomerMonthlySignupPeriodSerializer(serializers.Serializer):
    months = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class CustomerMonthlySignupTrendSerializer(serializers.Serializer):
    month = serializers.CharField()
    count = serializers.IntegerField()


class CustomerMonthlySignupReportDataSerializer(serializers.Serializer):
    period = CustomerMonthlySignupPeriodSerializer()
    monthly_trend = CustomerMonthlySignupTrendSerializer(many=True)


class CustomerMonthlySignupReportSerializer(serializers.Serializer):
    success = serializers.BooleanField(default=True)
    data = CustomerMonthlySignupReportDataSerializer()
