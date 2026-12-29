# campaign_api/services/selection.py
"""Turn a campaign's selections into the products it covers."""
from category_api.services.category import get_category_descendant_ids
from campaign_api.constants import SelectionKind
from campaign_api.models import CampaignSelection
from product_api.models import Product


def resolve_selection(campaign):
    """
    The active products a campaign covers, as
    ``{product_id: (override_type, override_value, is_manual)}``.

    Products come from hand-picked products, categories (with their
    sub-categories when asked) and brands, minus the excluded products.
    A hand-picked product keeps its override; a product reached more than
    once keeps the hand-picked entry.
    """
    selections = list(
        CampaignSelection.objects.filter(campaign=campaign)
    )
    excluded = {
        s.product_id for s in selections
        if s.kind == SelectionKind.EXCLUDE_PRODUCT
    }
    result = {}

    category_ids = set()
    brand_ids = set()
    for selection in selections:
        if selection.kind == SelectionKind.CATEGORY:
            if selection.include_descendants:
                category_ids |= get_category_descendant_ids(
                    selection.category
                )
            else:
                category_ids.add(selection.category_id)
        elif selection.kind == SelectionKind.BRAND:
            brand_ids.add(selection.brand_id)

    if category_ids:
        for pk in Product.objects.filter(
            is_active=True, categories__in=category_ids,
        ).values_list('pk', flat=True).distinct():
            result[pk] = ('', None, False)
    if brand_ids:
        for pk in Product.objects.filter(
            is_active=True, brand_id__in=brand_ids,
        ).values_list('pk', flat=True):
            result[pk] = ('', None, False)

    picked = {
        s.product_id: s for s in selections
        if s.kind == SelectionKind.PRODUCT
    }
    active = set(
        Product.objects.filter(
            is_active=True, pk__in=list(picked),
        ).values_list('pk', flat=True)
    )
    for pk, selection in picked.items():
        if pk in active:
            result[pk] = (
                selection.override_type, selection.override_value, True,
            )

    for pk in excluded:
        result.pop(pk, None)
    return result
