# customer_api/services/customer_verification.py
from django.db.models import Exists, OuterRef
from rest_framework.exceptions import NotFound

from customer_api.models import CustomerProfile


def get_customer_verification(customer_id):
    """
    Whether a customer's email and phone are verified, from one query.

    Same rules as elsewhere: the phone is verified when a verified record
    exists for the account's *current* phone (`sms_api`), the email when
    the account has an email and a verified email record (the users API's
    `email_verified`). Raises `NotFound` for an unknown customer.
    """
    # Imported here: both apps import from customer_api at load time.
    from email_api.models import EmailVerification
    from sms_api.models import PhoneVerification

    if not str(customer_id).isdigit():
        raise NotFound("Customer not found.")
    row = (
        CustomerProfile.objects.filter(pk=customer_id)
        .annotate(
            has_verified_email=Exists(
                EmailVerification.objects.filter(
                    user_id=OuterRef("user_id"),
                    verified_at__isnull=False,
                )
            ),
            has_verified_phone=Exists(
                PhoneVerification.objects.filter(
                    user_id=OuterRef("user_id"),
                    phone=OuterRef("user__phone"),
                    verified_at__isnull=False,
                )
            ),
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
