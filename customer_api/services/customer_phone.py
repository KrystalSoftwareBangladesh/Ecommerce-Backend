# customer_api/services/customer_phone.py
"""Staff change a customer's phone, which is ``User.phone`` (issue #731)."""
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from user_api.models import User
from user_api.phone import clean_user_phone


@transaction.atomic
def change_customer_phone(customer, phone):
    """
    Set the customer account's ``User.phone`` and nothing else.

    The number must be in the stored form (``USER_PHONE_PATTERN``) and
    belong to no other user. A phone can be replaced, never cleared, and
    only a customer account is changed: a staff or owner phone is managed
    in Users. ``CustomerProfile.phone`` is left alone. Verification is tied
    to the current phone, so the new number starts unverified.
    """
    user = User.objects.select_for_update().get(pk=customer.user_id)
    if user.is_deleted:
        raise ValidationError("This customer's account is deleted.")
    if user.role != "CUSTOMER":
        raise ValidationError(
            "This account is staff or owner. Change its phone in Users.")

    new_phone = clean_user_phone(phone, exclude_pk=user.pk)
    if new_phone is None:
        raise ValidationError({"phone": ["A phone number is required."]})
    if new_phone == user.phone:
        return customer

    user.phone = new_phone
    try:
        user.save(update_fields=["phone", "updated_at"])
    except IntegrityError:
        # Another account took the number between the check and the save.
        raise ValidationError(
            {"phone": ["A user with this phone number already exists."]})
    customer.user = user
    return customer
