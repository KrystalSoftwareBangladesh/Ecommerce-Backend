# product_api/services/brand_storefront.py
"""Read helpers behind the storefront brand page (issue #969)."""
from category_api.models import Category
from product_api.models import Product
from product_api.services.pricing import get_storefront_price_range


def get_brand_price_range(brand):
    """
    Minimum and maximum effective price of the brand's storefront-visible
    products. Same rule as the category price range: both come from
    ``get_storefront_price_range``.
    """
    price_range = get_storefront_price_range(brand=brand)

    return {
        "brand_id": brand.id,
        "min_price": price_range["min_price"],
        "max_price": price_range["max_price"],
    }


def get_brand_categories(brand):
    """
    Active categories holding at least one active product of the brand,
    plus every ancestor of those.

    The product list's ``categories`` filter is descendant-inclusive
    (issue #905), so an ancestor of a category that holds a brand
    product always yields a non-empty list when used as a filter.
    Ordered like the normal category list.
    """
    direct_ids = set(
        Product.categories.through.objects.filter(
            product__brand=brand,
            product__is_active=True,
            product__deleted_at__isnull=True,
            category__is_active=True,
            category__deleted_at__isnull=True,
        ).values_list("category_id", flat=True)
    )

    if not direct_ids:
        return Category.objects.none()

    # One query for the (small) category tree, then climb in memory.
    parents = dict(
        Category.objects.filter(
            is_active=True, deleted_at__isnull=True,
        ).values_list("id", "parent_id")
    )

    category_ids = set()
    for category_id in direct_ids:
        while category_id is not None and category_id not in category_ids:
            category_ids.add(category_id)
            category_id = parents.get(category_id)

    return Category.objects.filter(id__in=category_ids)
