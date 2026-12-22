# customer_api/services/shipping_phone_migration.py
"""
Fill an empty ``User.phone`` from the customer's shipping addresses
(issue #737).

``plan_shipping_phone_migration`` only reads; ``apply_plan`` writes the
``ready`` rows, and only into an empty phone, so nothing is ever
overwritten and a re-run is safe. The addresses and
``CustomerProfile.phone`` are left as they are.
"""
from collections import defaultdict

from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone

from customer_api.models import CustomerAddress, CustomerProfile
from customer_api.services.profile_phone_migration import (
    INVALID,
    READY,
    TAKEN,
    to_user_phone,
)
from user_api.models import User

CLAIMED_TWICE = "claimed_by_several_customers"
NO_PHONE = "no_shipping_phone"


def _shipping_addresses():
    """Active shipping addresses that carry a phone, newest first."""
    return (
        CustomerAddress.objects
        .filter(
            address_type=CustomerAddress.AddressType.SHIPPING,
            is_active=True, deleted_at__isnull=True,
        )
        .exclude(phone__isnull=True).exclude(phone__exact="")
        .order_by("-created_at", "-id")
    )


def plan_shipping_phone_migration():
    """
    One dict per customer that has no ``User.phone`` (read-only). A customer
    with no active shipping address that carries a phone (no address,
    billing only, inactive only, blank phone) gets the ``NO_PHONE`` status
    and empty address fields, so the report shows who is left without one.
    Otherwise the newest address whose
    phone converts to the stored form is used; ``candidates`` is how many
    distinct usable phones the customer's addresses had.
    """
    profiles = (
        CustomerProfile.objects
        .filter(Q(user__phone__isnull=True) | Q(user__phone=""))
        .filter(user__is_deleted=False)
        .select_related("user")
        .prefetch_related(Prefetch(
            "addresses", queryset=_shipping_addresses(),
            to_attr="shipping_with_phone"))
        .order_by("id")
    )
    rows = []
    for profile in profiles:
        addresses = profile.shipping_with_phone
        if not addresses:
            rows.append({
                "profile_id": profile.id,
                "user_id": profile.user_id,
                "email": profile.user.email or "",
                "address_id": "",
                "address_phone": "",
                "new_phone": "",
                "candidates": 0,
                "status": NO_PHONE,
            })
            continue
        usable = [
            (address, to_user_phone(address.phone)) for address in addresses
        ]
        usable = [(a, phone) for a, phone in usable if phone]
        chosen = usable[0] if usable else (addresses[0], None)
        address, target = chosen
        rows.append({
            "profile_id": profile.id,
            "user_id": profile.user_id,
            "email": profile.user.email or "",
            "address_id": address.id,
            "address_phone": address.phone,
            "new_phone": target or "",
            "candidates": len({phone for _, phone in usable}),
            "status": READY if target else INVALID,
        })

    ready = [row for row in rows if row["status"] == READY]
    claims = defaultdict(list)
    for row in ready:
        claims[row["new_phone"]].append(row)
    owners = set(
        User.objects.filter(phone__in=list(claims))
        .values_list("phone", flat=True)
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


def count_customers_without_phone():
    """How many customers have no ``User.phone`` at all (for the summary)."""
    return (
        CustomerProfile.objects
        .filter(Q(user__phone__isnull=True) | Q(user__phone=""))
        .filter(user__is_deleted=False)
        .count()
    )


@transaction.atomic
def apply_plan(rows):
    """Write the ``ready`` rows; returns how many users were updated."""
    updated = 0
    for row in rows:
        if row["status"] != READY:
            continue
        # Only an empty phone is filled: never overwrite, safe to re-run.
        updated += User.objects.filter(
            Q(phone__isnull=True) | Q(phone=""), pk=row["user_id"],
        ).update(phone=row["new_phone"], updated_at=timezone.now())
    return updated
