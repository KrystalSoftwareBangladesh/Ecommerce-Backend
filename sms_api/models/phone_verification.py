# sms_api/models/phone_verification.py
from django.db import models
from django.utils import timezone

from EcommerceBackend.core.models import TimeStampedModel
from user_api.models import User


class PhoneVerification(TimeStampedModel):
    """
    One SMS code sent to verify ``phone`` for ``user`` (issue #681).
    Nothing is stored on ``User``: a phone counts as verified when a
    verified record exists for the user's *current* phone, so changing the
    phone makes it unverified again.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="phone_verifications",
    )
    # The number the code was sent to (the user's phone at that moment).
    phone = models.CharField(max_length=20)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["user", "phone"],
                name="phone_ver_user_phone_idx",
            ),
        ]

    @property
    def is_verified(self):
        return self.verified_at is not None

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    def __str__(self):
        return f"Phone verification -> {self.phone}"
