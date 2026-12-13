# customer_api/services/profile_phone_migration.py
"""
Copy ``CustomerProfile.phone`` onto ``User.phone`` (issue #671).

``plan_profile_phone_migration`` only reads; ``apply_plan`` writes. A row is
either ``ready`` or skipped with a reason a person can act on. Nothing is
ever overwritten and ``CustomerProfile.phone`` is left as it is.
"""
import re
from collections import defaultdict

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from EcommerceBackend.core.phone import normalize_phone
from customer_api.models import CustomerProfile
from user_api.models import User

READY = "ready"
ALREADY = "already_set"
USER_HAS_OTHER = "user_has_other_phone"
INVALID = "invalid"
TAKEN = "taken_by_other_user"
CLAIMED_TWICE = "claimed_by_several_profiles"


def to_user_phone(raw):
    """
    The ``User.phone`` stored form of a profile phone, or None. The value is
    tried as written, as an international number missing its ``+`` and with
    the ``+88`` country prefix; the first that matches
    ``USER_PHONE_PATTERN`` wins.
    """
    phone = normalize_phone(raw)
    if not phone:
        return None
    if phone.startswith("+"):
        candidates = [phone]
    else:
        candidates = ["+" + phone, "+88" + phone]
    for candidate in candidates:
        if re.match(settings.USER_PHONE_PATTERN, candidate):
            return candidate
    return None


def plan_profile_phone_migration():
    """Return one dict per profile that has a phone (read-only)."""
    profiles = (
        CustomerProfile.objects
        .exclude(phone__isnull=True).exclude(phone__exact="")
        .select_related("user")
        .order_by("id")
    )
    rows = []
    for profile in profiles:
        user = profile.user
        target = to_user_phone(profile.phone)
        row = {
            "profile_id": profile.id,
            "user_id": user.id,
            "email": user.email or "",
            "profile_phone": profile.phone,
            "user_phone": user.phone or "",
            "new_phone": target or "",
            "status": READY,
        }
        if user.phone:
            row["status"] = ALREADY if user.phone == target else USER_HAS_OTHER
        elif target is None:
            row["status"] = INVALID
        rows.append(row)

    ready = [row for row in rows if row["status"] == READY]
    claims = defaultdict(list)
    for row in ready:
        claims[row["new_phone"]].append(row)
    owners = dict(
        User.objects.filter(phone__in=list(claims))
        .values_list("phone", "id")
    )
    for phone, claimants in claims.items():
        if phone in owners:
            status = TAKEN
        elif len(claimants) > 1:
            status = CLAIMED_TWICE
        else:
            continue
        for row in claimants:
            row["status"] = status
    return rows


@transaction.atomic
def apply_plan(rows):
    """Write the ``ready`` rows; returns how many users were updated."""
    updated = 0
    for row in rows:
        if row["status"] != READY:
            continue
        # Only an empty phone is filled: never overwrite, safe to re-run.
        updated += User.objects.filter(
            pk=row["user_id"], phone__isnull=True,
        ).update(phone=row["new_phone"], updated_at=timezone.now())
    return updated
