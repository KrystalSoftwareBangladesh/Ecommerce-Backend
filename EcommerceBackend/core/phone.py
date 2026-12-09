# EcommerceBackend/core/phone.py
"""
Business-agnostic phone number handling, shared by every app that stores a
phone. One stored form: separators removed, an optional leading `+` kept,
7-15 digits. A storefront may add a stricter local check of its own.
"""
import re


PHONE_SEPARATORS = re.compile(r"[\s\-().]")
PHONE_PATTERN = re.compile(r"^\+?\d{7,15}$")
INVALID_PHONE_MESSAGE = (
    "Enter a valid phone number: 7 to 15 digits, optionally starting "
    "with +."
)


def normalize_phone(value):
    """Return `value` with separators removed; "" for a blank value."""
    return PHONE_SEPARATORS.sub("", (value or "").strip())


def is_valid_phone(value):
    """True when `value`, once normalised, is a valid phone number."""
    return bool(PHONE_PATTERN.match(normalize_phone(value)))
