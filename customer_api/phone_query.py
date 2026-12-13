# customer_api/phone_query.py
"""
Database-side validity of ``User.phone`` and ``User.email``, shared by the
customers list filters and the customers overview (issues #723, #733).
Built from ``Replace`` and ``__regex``, which run on every database, unlike
REGEXP_REPLACE.
"""
from django.db.models import Q, Value
from django.db.models.functions import NullIf, Replace

# The separators EcommerceBackend.core.phone ignores.
PHONE_SEPARATORS = (" ", "\t", "\n", "\r", "-", "(", ")", ".")
# [0-9], not \d: the same digits on every database.
VALID_PHONE_REGEX = r"^\+?[0-9]{7,15}$"
VALID_EMAIL_REGEX = r"^[^@ ]+@[^@ ]+\.[^@ ]+$"


def annotate_user_phone(queryset):
    """
    Annotate ``shown_phone`` (``User.phone``, NULL when blank) and
    ``cleaned_phone`` (the same with separators removed) on a queryset of
    customer profiles.
    """
    cleaned = NullIf("user__phone", Value(""))
    for separator in PHONE_SEPARATORS:
        cleaned = Replace(cleaned, Value(separator), Value(""))
    return queryset.annotate(
        shown_phone=NullIf("user__phone", Value("")),
        cleaned_phone=cleaned,
    )


def valid_phone_q():
    """Filter for annotated rows whose phone is a valid number."""
    return Q(cleaned_phone__regex=VALID_PHONE_REGEX)


def valid_email_q():
    """Filter for customer profiles whose account email looks valid."""
    return Q(user__email__regex=VALID_EMAIL_REGEX)
