# user_api/services.py
from django.db import transaction

from rest_framework.exceptions import ValidationError


@transaction.atomic
def delete_group(*, group):
    """
    Delete a role (`django.contrib.auth.models.Group`).

    Business Rules
    --------------
    - A role assigned to any user cannot be deleted; the user(s) must be
      moved to another role first.
    """
    if group.user_set.exists():
        raise ValidationError(
            'This role is assigned to one or more users and cannot be '
            'deleted.'
        )

    group.delete()
