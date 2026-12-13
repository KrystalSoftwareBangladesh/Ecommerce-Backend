# user_api/credentials.py
"""
Find the account a login credential belongs to (issue #698): the email, the
username or the phone number, in that order. Used by the login endpoint and
by `EmailOrUsernameBackend`, so both always agree.
"""
import re

from django.conf import settings

from EcommerceBackend.core.phone import normalize_phone

from user_api.models import User

# Digits with an optional leading "+" (separators are already removed).
PHONE_LIKE = re.compile(r"^\+?\d{7,15}$")


def phone_candidates(credential):
    """
    The stored forms a phone-like credential may stand for, e.g.
    `+8801711000001`, `8801711000001` and `01711000001` all give
    `+8801711000001` with the default `+88` prefix. Empty for anything that
    is not phone-like.
    """
    phone = normalize_phone(credential)
    if not PHONE_LIKE.match(phone):
        return []
    if phone.startswith("+"):
        return [phone]
    candidates = []
    if phone.startswith("0"):
        # A local number: complete it with the deployment's prefix.
        candidates.append(f"{settings.USER_PHONE_LOGIN_PREFIX}{phone}")
    else:
        candidates.append(f"+{phone}")
    return candidates


def find_user_by_credential(credential):
    """
    The user for an email, username or phone, or None. Email and username
    ignore case; a phone is matched against `User.phone`. A soft-deleted
    account is never found. Whether the account may log in is the caller's
    decision (password, `is_active`).
    """
    credential = (credential or "").strip()
    if not credential:
        return None

    users = User.objects.filter(is_deleted=False).order_by("id")

    user = users.filter(email__iexact=credential).first()
    if user:
        return user

    user = (
        users.filter(username=credential).first()
        or users.filter(username__iexact=credential).first()
    )
    if user:
        return user

    for phone in phone_candidates(credential):
        user = users.filter(phone=phone).first()
        if user:
            return user
    return None
