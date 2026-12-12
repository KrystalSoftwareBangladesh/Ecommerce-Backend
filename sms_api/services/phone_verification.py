# sms_api/services/phone_verification.py
"""
Phone verification by SMS code (issue #681). The code is sent through the
normal SMS gateway (``SmsService``); only a keyed hash of it is stored.
"""
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.exceptions import Throttled, ValidationError

from sms_api.constants import SmsType
from sms_api.models import PhoneVerification
from sms_api.services.sms import SmsService

CODE_LENGTH = 6
CODE_EXPIRY_MINUTES = 10
MAX_WRONG_ATTEMPTS = 5
RESEND_AFTER_SECONDS = 120
MAX_REQUESTS_PER_HOUR = 5


def _hash_code(user, phone, code):
    return salted_hmac(
        "phone-verification", f"{user.pk}:{phone}:{code}",
    ).hexdigest()


def is_phone_verified(user):
    """True when the user's current phone has a verified record."""
    if not user.phone:
        return False
    return PhoneVerification.objects.filter(
        user=user, phone=user.phone, verified_at__isnull=False,
    ).exists()


@transaction.atomic
def request_code(user):
    """Send a new code to the user's phone. Returns the record."""
    phone = user.phone
    if not phone:
        raise ValidationError("Your account has no phone number.")
    if is_phone_verified(user):
        raise ValidationError("Your phone number is already verified.")

    now = timezone.now()
    recent = PhoneVerification.objects.filter(user=user).order_by("-id")
    latest = recent.first()
    if latest and now - latest.created_at < timedelta(
            seconds=RESEND_AFTER_SECONDS):
        raise Throttled(detail=(
            "A code was sent recently. Please wait 2 minutes before "
            "requesting another."
        ))
    if recent.filter(
            created_at__gte=now - timedelta(hours=1)
    ).count() >= MAX_REQUESTS_PER_HOUR:
        raise Throttled(detail=(
            "Too many codes requested. Please try again in an hour."
        ))

    code = "".join(
        str(secrets.randbelow(10)) for _ in range(CODE_LENGTH)
    )
    verification = PhoneVerification.objects.create(
        user=user,
        phone=phone,
        code_hash=_hash_code(user, phone, code),
        expires_at=now + timedelta(minutes=CODE_EXPIRY_MINUTES),
    )
    SmsService.queue(
        sms_type=SmsType.PHONE_VERIFICATION,
        recipient=phone,
        message=(
            f"{settings.PROJECT_NAME}: your verification code is {code}. "
            f"It expires in {CODE_EXPIRY_MINUTES} minutes."
        ),
        # The code is a secret: staff reading the SMS log never see it.
        redacted_message=(
            f"{settings.PROJECT_NAME}: your verification code is "
            f"{'*' * CODE_LENGTH}. It expires in {CODE_EXPIRY_MINUTES} "
            "minutes."
        ),
        related_user=user,
        metadata={"verification_id": verification.id},
    )
    return verification


def confirm_code(user, code):
    """Check the code against the latest one sent for the current phone."""
    # The error is raised after the transaction block: raising inside it
    # would roll back the wrong-attempt count.
    with transaction.atomic():
        verification = (
            PhoneVerification.objects.select_for_update()
            .filter(
                user=user, phone=user.phone or "", verified_at__isnull=True,
            )
            .order_by("-id")
            .first()
        )
        if verification is None or verification.is_expired:
            error = "No active code. Request a new verification code."
        elif verification.attempts >= MAX_WRONG_ATTEMPTS:
            error = (
                "Too many wrong attempts. Request a new verification code."
            )
        elif constant_time_compare(
                _hash_code(user, verification.phone, code),
                verification.code_hash):
            verification.verified_at = timezone.now()
            verification.save(update_fields=["verified_at", "updated_at"])
            return verification
        else:
            verification.attempts += 1
            verification.save(update_fields=["attempts", "updated_at"])
            left = MAX_WRONG_ATTEMPTS - verification.attempts
            error = "Incorrect code." + (
                f" {left} attempt(s) left." if left
                else " Request a new verification code."
            )
    raise ValidationError(error)
