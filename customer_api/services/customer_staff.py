# customer_api/services/customer_staff.py
"""Turn a customer account into a staff account (issue #677)."""
from django.db import transaction
from rest_framework.exceptions import ValidationError

from user_api.models import User


@transaction.atomic
def convert_customer_to_staff(customer):
    """
    Change the customer's role from CUSTOMER to STAFF and nothing else:
    the profile, orders, cart and addresses are kept, no role (group) is
    assigned and the password is not touched. One-way.
    """
    user = User.objects.select_for_update().get(pk=customer.user_id)

    if user.is_deleted or not user.is_active or not customer.is_active:
        raise ValidationError(
            "This customer is inactive or deleted and cannot be "
            "converted to staff."
        )
    if user.role != "CUSTOMER":
        raise ValidationError(
            "This account is already staff or owner."
        )

    user.role = "STAFF"
    user.save(update_fields=["role", "updated_at"])
    customer.user = user
    return customer
