# email_api/services/contacts.py
"""Do-not-email list (mirrors sms_api.services.contacts' do-not-message)."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email

from rest_framework.exceptions import ValidationError

from email_api.models import EmailDoNotMessage


def canonical_email(raw):
    """The one form used to compare addresses: stripped and lower-cased.
    "" when the value is not a valid email."""
    value = (raw or "").strip().lower()
    if not value:
        return ""
    try:
        validate_email(value)
    except DjangoValidationError:
        return ""
    return value


def add_do_not_email(email, note, user):
    """Put an address on the do-not-email list."""
    canonical = canonical_email(email)
    if not canonical:
        raise ValidationError(
            {"email": ["Enter a valid email address."]})
    if EmailDoNotMessage.objects.filter(email=canonical).exists():
        raise ValidationError(
            {"email": ["This address is already on the list."]})
    return EmailDoNotMessage.objects.create(
        email=canonical, note=(note or "").strip()[:200], created_by=user)
