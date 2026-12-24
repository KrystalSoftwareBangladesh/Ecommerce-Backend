# product_api/services/product_warranty.py
"""Bulk change of the warranty of several products (issue #922)."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from product_api.models import Product

MAX_BULK_WARRANTY_PRODUCTS = 100


def bulk_update_product_warranty(
    *, product_ids, warranty, updated_by=None, dry_run=False,
):
    """
    Set ``warranty`` (short text; ``""`` clears it) on several products.

    All-or-nothing: an unknown or deleted product, or more than
    ``MAX_BULK_WARRANTY_PRODUCTS`` ids, raises ``ValidationError`` and
    changes nothing. A product that already has the target value is
    reported as unchanged and is not rewritten (its ``updated_at`` is
    kept). With ``dry_run`` nothing is written and the report shows what
    would happen.

    The changed rows are written in one query inside one transaction,
    which sets ``warranty``, ``updated_by`` and ``updated_at`` together.

    Returns ``{"warranty", "dry_run", "to_change", "unchanged",
    "updated"}``; ``to_change`` holds ``{"id", "name", "current_warranty"}``
    and ``unchanged`` holds ``{"id", "name"}``, both in the order the ids
    were given.
    """
    warranty = (warranty or '').strip()
    ids = list(dict.fromkeys(product_ids))
    if not ids:
        raise ValidationError({'product_ids': 'Select at least one product.'})
    if len(ids) > MAX_BULK_WARRANTY_PRODUCTS:
        raise ValidationError({
            'product_ids': (
                f'At most {MAX_BULK_WARRANTY_PRODUCTS} products can be '
                'changed at once.'
            ),
        })

    with transaction.atomic():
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

        to_change = []
        unchanged = []
        for product_id in ids:
            product = found[product_id]
            if product.warranty == warranty:
                unchanged.append({'id': product.id, 'name': product.name})
            else:
                to_change.append({
                    'id': product.id,
                    'name': product.name,
                    'current_warranty': product.warranty,
                })

        updated = 0
        if to_change and not dry_run:
            updated = Product.objects.filter(
                id__in=[item['id'] for item in to_change],
            ).update(
                warranty=warranty,
                updated_by=updated_by,
                updated_at=timezone.now(),
            )

    return {
        'warranty': warranty,
        'dry_run': dry_run,
        'to_change': to_change,
        'unchanged': unchanged,
        'updated': updated,
    }
