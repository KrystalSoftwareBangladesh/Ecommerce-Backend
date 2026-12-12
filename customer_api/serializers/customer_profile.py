from django.contrib.auth import get_user_model

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

import uuid

from EcommerceBackend.core.serializers.fields import PhoneField

from customer_api.models import CustomerProfile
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

    class Meta:
        model = CustomerProfile
        fields = [
            "first_name", "middle_name", "last_name",
            "phone", "facebook_profile_url", "notes",
        ]

    def update(self, instance, validated_data):
        user_data = validated_data.pop("user", {})
        for attr, value in user_data.items():
            setattr(instance.user, attr, value)
        instance.user.save()

        return super().update(instance, validated_data)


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


class CustomerProfileListSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone = serializers.CharField(source="account_phone", read_only=True)

    class Meta:
        model = CustomerProfile
        fields = ["id", "full_name", "email", "phone",
                  "facebook_profile_url", "customer_type", "created_at"]


class CustomerProfileDetailSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(
        source="user.first_name", read_only=True)
    middle_name = serializers.CharField(
        source="user.middle_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)
    phone = serializers.CharField(source="account_phone", read_only=True)
    phone_verified = serializers.SerializerMethodField()
    # The account behind the profile, e.g. to read its phone verification
    # history (`/api/v1/phone-verifications/?user=<id>`).
    user_id = serializers.IntegerField(read_only=True)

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
            "updated_at",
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
