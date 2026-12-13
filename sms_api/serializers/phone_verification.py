# sms_api/serializers/phone_verification.py
from django.utils import timezone

from rest_framework import serializers

from sms_api.models import PhoneVerification
from sms_api.services.phone_verification import MAX_WRONG_ATTEMPTS

VERIFIED = "VERIFIED"
PENDING = "PENDING"
EXPIRED = "EXPIRED"
LOCKED = "LOCKED"


class PhoneVerificationSerializer(serializers.ModelSerializer):
    """
    One code that was sent. Never includes the code or its hash. ``status``
    is VERIFIED, LOCKED (too many wrong attempts), EXPIRED or PENDING.
    """

    status = serializers.SerializerMethodField()

    class Meta:
        model = PhoneVerification
        fields = [
            "id",
            "user",
            "phone",
            "attempts",
            "expires_at",
            "verified_at",
            "created_at",
            "status",
        ]
        read_only_fields = fields

    def get_status(self, obj) -> str:
        if obj.verified_at:
            return VERIFIED
        if obj.attempts >= MAX_WRONG_ATTEMPTS:
            return LOCKED
        if timezone.now() >= obj.expires_at:
            return EXPIRED
        return PENDING
