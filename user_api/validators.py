# user_api/validators.py
import re

from django.conf import settings
from django.core.exceptions import ValidationError


def validate_user_phone(value):
    """
    Model-field validator for ``User.phone``: the value must be in the
    deployment's stored form (``USER_PHONE_PATTERN``). It runs on
    ``full_clean()`` and so in the Django admin form; the pattern is read
    at call time, so a settings change needs no migration. Blank is "no
    phone" and is skipped by Django before validators run.
    """
    if not re.match(settings.USER_PHONE_PATTERN, value or ""):
        raise ValidationError(settings.USER_PHONE_MESSAGE, code="invalid")
