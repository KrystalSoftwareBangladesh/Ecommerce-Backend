# user_api/phone.py
"""
Validation of ``User.phone``: one stored form, set by ``USER_PHONE_PATTERN``
(default: ``+88`` and 11 digits), unique across users, blank means none.
"""
import re

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from EcommerceBackend.core.phone import normalize_phone
from user_api.models import User


def clean_user_phone(value, exclude_pk=None):
    """
    Return the phone in its stored form, or None for a blank value.
    Raises ``ValidationError`` for a wrong format or a number another user
    already has.
    """
    phone = normalize_phone(value)
    if not phone:
        return None
    if not re.match(settings.USER_PHONE_PATTERN, phone):
        raise serializers.ValidationError(settings.USER_PHONE_MESSAGE)
    clash = User.objects.filter(phone=phone)
    if exclude_pk is not None:
        clash = clash.exclude(pk=exclude_pk)
    if clash.exists():
        raise serializers.ValidationError(
            "A user with this phone number already exists."
        )
    return phone


class UserPhoneValidationMixin:
    """``validate_phone`` for a ModelSerializer over ``User``."""

    def validate_phone(self, value):
        pk = self.instance.pk if self.instance is not None else None
        return clean_user_phone(value, exclude_pk=pk)


class PhoneVerifiedMixin:
    """
    ``get_phone_verified`` for a serializer declaring
    ``phone_verified = serializers.SerializerMethodField()``. A list view
    may annotate ``phone_verified`` on the queryset (one query for all
    rows); otherwise it is looked up per object.
    """

    @extend_schema_field(serializers.BooleanField())
    def get_phone_verified(self, obj):
        annotated = getattr(obj, "phone_verified", None)
        if annotated is not None:
            return annotated
        from sms_api.services.phone_verification import is_phone_verified
        return is_phone_verified(obj)
