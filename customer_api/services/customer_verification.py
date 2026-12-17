# customer_api/services/customer_verification.py
from django.db.models import Exists, OuterRef, Q
from rest_framework.exceptions import NotFound

from customer_api.models import CustomerProfile


def verified_email_exists():
    """`Exists` over a verified record for the user's *current* email."""
    from email_api.models import EmailVerification

    return Exists(
        EmailVerification.objects.filter(
            user_id=OuterRef("user_id"),
            email__iexact=OuterRef("user__email"),
            verified_at__isnull=False,
        )
    )


def verified_phone_exists():
    """`Exists` over a verified record for the user's *current* phone."""
    from sms_api.models import PhoneVerification

    return Exists(
        PhoneVerification.objects.filter(
            user_id=OuterRef("user_id"),
            phone=OuterRef("user__phone"),
            verified_at__isnull=False,
        )
    )


def email_verified_q():
    """Profiles whose account has an email and a verified email record."""
    return Q(verified_email_exists()) & ~Q(user__email__isnull=True) & ~Q(
        user__email="")


def phone_verified_q():
    """Profiles whose account has a phone with a verified record."""
    return Q(verified_phone_exists()) & ~Q(user__phone__isnull=True) & ~Q(
        user__phone="")


def get_customer_verification(customer_id):
    """
    Whether a customer's email and phone are verified, from one query.

    Same rules as elsewhere: the phone is verified when a verified record
    exists for the account's *current* phone (`sms_api`), the email when
    the account has an email and a verified record for that *current* email
    (the users API's `email_verified`). Raises `NotFound` for an unknown
    customer.
    """
    if not str(customer_id).isdigit():
        raise NotFound("Customer not found.")
    row = (
        CustomerProfile.objects.filter(pk=customer_id)
        .annotate(
            has_verified_email=verified_email_exists(),
            has_verified_phone=verified_phone_exists(),
        )
        .values(
            "id", "user__email", "user__phone",
            "has_verified_email", "has_verified_phone",
        )
        .first()
    )
    if row is None:
        raise NotFound("Customer not found.")
    return {
        "customer_id": row["id"],
        "email_verified": bool(
            row["user__email"] and row["has_verified_email"]
        ),
        "phone_verified": bool(
            row["user__phone"] and row["has_verified_phone"]
        ),
    }
