# user_api/serializers/auth.py
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework_simplejwt.tokens import RefreshToken

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.db import transaction

from email_api.constants import EmailType
from email_api.services import (
    EmailVerificationService, EmailService,
)
from EcommerceBackend.core.serializers.fields import PhoneField
from sms_api.services import queue_welcome_sms

from user_api.credentials import find_user_by_credential
from user_api.models import User
from user_api.phone import clean_user_phone


# One message for an unknown account and a wrong password (issue #698).
INVALID_CREDENTIAL = "Invalid credential"


class TokenSerializer(serializers.Serializer):
    credential = serializers.CharField(write_only=True)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        password = attrs["password"]

        user = find_user_by_credential(attrs["credential"])
        if user is None:
            # Spend the same time as a real check, and say the same thing as
            # for a wrong password: login never reveals which accounts exist.
            User().set_password(password)
            raise AuthenticationFailed(INVALID_CREDENTIAL)

        if not user.check_password(password):
            raise AuthenticationFailed(INVALID_CREDENTIAL)

        # Only after the right password, so it reveals nothing to a guesser.
        if not user.is_active:
            raise PermissionDenied("This account is deactivated.")

        refresh = RefreshToken.for_user(user)

        return {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "user_id": user.id,
            "email": user.email,
            "username": user.username,
            "roles": [g.name for g in user.groups.all()],
            "message": "Login successful",
        }


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True, required=True)
    new_password = serializers.CharField(
        write_only=True, required=True, validators=[validate_password])
    confirm_new_password = serializers.CharField(
        write_only=True, required=True)

    def validate(self, data):
        """
            Ensure old password is correct and new passwords match.
        """
        user = self.context['request'].user

        if not user.check_password(data['old_password']):
            raise serializers.ValidationError({"old_password": "Incorrect old password."})  # noqa

        if data['new_password'] != data['confirm_new_password']:
            raise serializers.ValidationError({"new_password": "New passwords do not match."})  # noqa

        return data

    def update(self, instance, validated_data):
        """
            Update user's password.
        """
        instance.set_password(validated_data['new_password'])
        instance.save()
        return instance


class CustomerSignupSerializer(serializers.Serializer):
    """
    Serializer for customer registration (public signup).
    Creates User + CustomerProfile atomically.
    """
    email = serializers.EmailField(write_only=True, required=True)
    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
        style={'input_type': 'password'}
    )
    confirm_password = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'}
    )
    first_name = serializers.CharField(write_only=True, required=True)
    last_name = serializers.CharField(
        write_only=True, required=False, allow_blank=True, default=""
    )
    middle_name = serializers.CharField(
        write_only=True, required=False, allow_blank=True, default=""
    )
    phone = PhoneField()

    # Read-only response fields
    id = serializers.IntegerField(read_only=True)
    user_id = serializers.IntegerField(read_only=True)
    customer_type = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    refresh = serializers.CharField(read_only=True)
    access = serializers.CharField(read_only=True)

    def validate_email(self, value):
        """
            Ensure email is unique.
        """
        value = value.strip().lower()
        if User.objects.filter(email=value).exists():
            # Also reached by an account created when a guest asked a
            # product question: its owner sets a password through
            # "forgot password", never through signup.
            raise serializers.ValidationError(
                "An account with this email already exists. Log in, or "
                "use \"Forgot password\" to set a password for it."
            )
        return value

    def validate_phone(self, value):
        """Same stored form as User.phone: format and one account each."""
        return clean_user_phone(value)

    def validate(self, data):
        """Validate password confirmation."""
        password = data.get('password')
        confirm_password = data.get('confirm_password')

        if password != confirm_password:
            raise serializers.ValidationError({
                'confirm_password': 'Passwords do not match.'
            })

        return data

    @transaction.atomic
    def create(self, validated_data):
        """
            Create User and CustomerProfile atomically.
            Return customer profile with JWT tokens.
        """
        from customer_api.models import CustomerProfile

        # Extract data
        email = validated_data.pop('email')
        password = validated_data.pop('password')
        validated_data.pop('confirm_password')  # Remove confirm_password

        first_name = validated_data.pop('first_name')
        last_name = validated_data.pop('last_name', '')
        middle_name = validated_data.pop('middle_name', '')
        phone = validated_data.pop('phone')

        # Create User with email as both email and username
        user = User.objects.create_user(
            email=email,
            username=email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            middle_name=middle_name,
            phone=phone,
            role='CUSTOMER',
            is_active=True,
        )

        # Create CustomerProfile
        profile = CustomerProfile.objects.create(
            user=user,
            phone=phone,
            customer_type='WEBSITE',
        )

        # Create email verification token
        verification, raw_token = EmailVerificationService.create(
            user=user,
        )

        verification_url = (
            f"{settings.FRONTEND_BASE_URL.rstrip('/')}"
            f"/verify-email?token={raw_token}"
        )

        # Queue verification email
        EmailService.queue(
            email_type=EmailType.EMAIL_VERIFICATION,
            recipient=user.email,
            context={
                "user_name": user.full_name or user.email,
                "verification_url": verification_url,
            },
            related_user=user,
            metadata={
                "verification_id": verification.id,
            },
            idempotency_key=(
                f"EMAIL_VERIFICATION:{verification.id}"
            ),
        )

        # Queue welcome email
        EmailService.queue(
            email_type=EmailType.WELCOME,
            recipient=user.email,
            context={
                "user_name": user.full_name or user.email,
                "frontend_url": settings.FRONTEND_BASE_URL,
            },
            related_user=user,
            idempotency_key=f"WELCOME:signup:{user.id}",
        )

        # Queue welcome SMS (never fails the sign-up)
        queue_welcome_sms(user)

        # Generate JWT tokens
        refresh = RefreshToken.for_user(user)

        # Return profile with tokens
        return {
            'id': profile.id,
            'user_id': user.id,
            'email': user.email,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'middle_name': user.middle_name,
            'phone': user.phone,
            'customer_type': profile.customer_type,
            'created_at': profile.created_at,
            'refresh': str(refresh),
            'access': str(refresh.access_token),
        }

    def to_representation(self, instance):
        """Return the created customer data with tokens."""
        return instance


class ChangeUserPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
    )
    confirm_password = serializers.CharField(
        write_only=True,
        required=True,
    )

    def validate(self, attrs):
        password = attrs.get("password")
        confirm_password = attrs.get("confirm_password")

        if password != confirm_password:
            raise serializers.ValidationError({
                "password": "Password do not match."
            })

        return attrs

    def update(self, instance, validated_data):
        password = validated_data["password"]

        instance.set_password(password)
        instance.save(update_fields=["password"])

        return instance


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(
        write_only=True,
        validators=[validate_password],
    )
    confirm_new_password = serializers.CharField(
        write_only=True,
    )

    def validate(self, attrs):
        if attrs["new_password"] != attrs["confirm_new_password"]:
            raise serializers.ValidationError({
                "confirm_new_password": "Passwords do not match."
            })

        return attrs
