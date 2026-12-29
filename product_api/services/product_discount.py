# product_api/services/product_discount.py
"""
Setting and removing product discounts (issue #955), one product or many.

The price rule itself is in ``pricing``; this module decides whether a
discount may be stored on a product and writes it. A discount is changed
only here, never through the normal product create/update.
"""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from product_api.models import DiscountType, Product
from product_api.services.pricing import discounted_price

MAX_BULK_DISCOUNT_PRODUCTS = 100

UPCOMING = 'UPCOMING'
OUT_OF_STOCK = 'OUT_OF_STOCK'
AMOUNT_NOT_BELOW_PRICE = 'AMOUNT_NOT_BELOW_PRICE'
NO_EFFECT = 'NO_EFFECT'

REASON_MESSAGES = {
    UPCOMING: 'An upcoming product cannot have a discount.',
    OUT_OF_STOCK: 'An out-of-stock product cannot have a discount.',
    AMOUNT_NOT_BELOW_PRICE: (
        'A flat discount must be less than the product price.'
    ),
    NO_EFFECT: 'This discount would not lower the price.',
}


def discount_block_reason(product, discount_type, discount_value):
    """
    Why ``product`` cannot take this discount, or ``None`` when it can.

    Shape rules (positive value, percentage below 100, dates) are checked
    by the serializer; these depend on the product.
    """
    if product.is_upcoming:
        return UPCOMING
    if product.is_out_of_stock:
        return OUT_OF_STOCK
    price = product.current_selling_price
    if discount_type == DiscountType.FLAT and discount_value >= price:
        return AMOUNT_NOT_BELOW_PRICE
    if discounted_price(price, discount_type, discount_value) is None:
        return NO_EFFECT
    return None


def _write(product_queryset, *, discount_type, discount_value, starts_at,
           ends_at, user):
    return product_queryset.update(
        discount_type=discount_type,
        discount_value=discount_value,
        discount_starts_at=starts_at,
        discount_ends_at=ends_at,
        updated_by=user,
        updated_at=timezone.now(),
    )


def set_product_discount(
    *, product, discount_type, discount_value, starts_at=None,
    ends_at=None, user=None,
):
    """Set or replace the discount of one product (it may be live)."""
    reason = discount_block_reason(product, discount_type, discount_value)
    if reason:
        field = (
            'discount_value' if reason in (AMOUNT_NOT_BELOW_PRICE, NO_EFFECT)
            else 'non_field_errors'
        )
        raise ValidationError({field: [REASON_MESSAGES[reason]]})

    _write(
        Product.objects.filter(pk=product.pk),
        discount_type=discount_type, discount_value=discount_value,
        starts_at=starts_at, ends_at=ends_at, user=user,
    )
    product.refresh_from_db()
    return product


def remove_product_discount(*, product, user=None):
    """Clear a product's discount (a no-op when it has none)."""
    if product.discount_type is not None:
        _write(
            Product.objects.filter(pk=product.pk),
            discount_type=None, discount_value=None,
            starts_at=None, ends_at=None, user=user,
        )
        product.refresh_from_db()
    return product


def _locked_products(ids, dry_run):
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise ValidationError({'product_ids': 'Select at least one product.'})
    if len(ids) > MAX_BULK_DISCOUNT_PRODUCTS:
        raise ValidationError({
            'product_ids': (
                f'At most {MAX_BULK_DISCOUNT_PRODUCTS} products can be '
                'changed at once.'
            ),
        })
    queryset = Product.objects.filter(id__in=ids, is_active=True)
    if not dry_run:
        queryset = queryset.select_for_update(of=('self',))
    found = {product.id: product for product in queryset}
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValidationError({
            'product_ids': (
                f'Unknown or deleted products: {missing}. '
                'Nothing was changed.'
            ),
        })
    return ids, found


class BulkDiscountBlocked(Exception):
    """
    Some products cannot take a bulk discount; nothing was changed.

    Carries the report in ``blocked`` (a list of ``{id, name, reason,
    message}``). It is not a ``ValidationError`` so the ids stay integers
    in the 400 body, which the view builds in the project's error shape.
    """

    def __init__(self, blocked):
        self.blocked = blocked
        self.message = (
            f'{len(blocked)} product(s) cannot take this change. '
            'Nothing was changed.'
        )
        super().__init__(self.message)


def bulk_set_product_discount(
    *, product_ids, discount_type, discount_value, starts_at=None,
    ends_at=None, user=None, dry_run=False,
):
    """
    Give several products the same discount, all or nothing.

    Any product that cannot take it (upcoming, out of stock, a flat amount
    not below its price) makes the whole request a 400 listing each such
    product with a ``reason``; nothing is written. With ``dry_run`` the same
    report comes back as a 200 and nothing is written either way.

    Returns ``{"dry_run", "to_change", "blocked", "updated"}``.
    """
    with transaction.atomic():
        ids, found = _locked_products(product_ids, dry_run)
        to_change, blocked = [], []
        for product_id in ids:
            product = found[product_id]
            reason = discount_block_reason(
                product, discount_type, discount_value,
            )
            entry = {'id': product.id, 'name': product.name}
            if reason:
                blocked.append({
                    **entry, 'reason': reason,
                    'message': REASON_MESSAGES[reason],
                })
            else:
                to_change.append(entry)

        if blocked and not dry_run:
            raise BulkDiscountBlocked(blocked)

        updated = 0
        if to_change and not blocked and not dry_run:
            updated = _write(
                Product.objects.filter(
                    id__in=[item['id'] for item in to_change],
                ),
                discount_type=discount_type, discount_value=discount_value,
                starts_at=starts_at, ends_at=ends_at, user=user,
            )

    return {
        'dry_run': dry_run, 'to_change': to_change,
        'blocked': blocked, 'updated': updated,
    }


def bulk_remove_product_discount(*, product_ids, user=None, dry_run=False):
    """
    Clear the discount of several products, all or nothing.

    Products without a discount are reported as ``unchanged`` and not
    rewritten. Returns ``{"dry_run", "to_change", "unchanged", "updated"}``.
    """
    with transaction.atomic():
        ids, found = _locked_products(product_ids, dry_run)
        to_change, unchanged = [], []
        for product_id in ids:
            product = found[product_id]
            entry = {'id': product.id, 'name': product.name}
            (to_change if product.discount_type is not None
             else unchanged).append(entry)

        updated = 0
        if to_change and not dry_run:
            updated = _write(
                Product.objects.filter(
                    id__in=[item['id'] for item in to_change],
                ),
                discount_type=None, discount_value=None,
                starts_at=None, ends_at=None, user=user,
            )

    return {
        'dry_run': dry_run, 'to_change': to_change,
        'unchanged': unchanged, 'updated': updated,
    }
