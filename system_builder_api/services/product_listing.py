# system_builder_api/services/product_listing.py
from django.db.models import Count, Q

from category_api.services import get_category_descendant_ids
from product_api.models import Product
from product_api.services import get_storefront_product_queryset

from system_builder_api.models import BuilderStep


def get_step_eligible_products(*, step: BuilderStep, user):
    """
    Return the storefront-visible, purchasable products eligible for
    a builder step.

    A product is eligible when it sits in one of the step's mapped
    categories (including descendants, for a mapping that opts in),
    and it is something checkout can actually sell: a positive price
    (upcoming products, whose price is hidden and which cannot be
    purchased, are never eligible), and at most one active variant (a
    product with two or more active variants is rejected by checkout's
    own variant resolution and would be a dead product page here).
    """
    mappings = step.category_mappings.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).select_related("category")

    category_ids = set()
    for mapping in mappings:
        if mapping.include_descendants:
            category_ids |= get_category_descendant_ids(mapping.category)
        else:
            category_ids.add(mapping.category_id)

    if not category_ids:
        return Product.objects.none()

    queryset = (
        get_storefront_product_queryset(user=user)
        .filter(
            categories__id__in=category_ids,
            current_selling_price__gt=0,
            is_upcoming=False,
        )
        .annotate(
            active_variant_count=Count(
                "variants",
                filter=Q(
                    variants__is_active=True,
                    variants__deleted_at__isnull=True,
                ),
                distinct=True,
            ),
        )
        .filter(active_variant_count__lte=1)
        .distinct()
    )

    return queryset
