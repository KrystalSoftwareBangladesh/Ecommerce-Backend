# customer_api/services/customer_activity.py
"""Read-only views of a customer's cart and wishlist, for staff."""
from decimal import Decimal

from django.db.models import Prefetch
from django.utils import timezone

from cart_api.services.cart import get_active_cart
from product_api.models import ProductImage
from product_api.services.pricing import (
    effective_price, live_campaign_rows_prefetch,
)
from wishlist_api.models import Wishlist


def _default_image_prefetch(lookup):
    return Prefetch(
        lookup,
        queryset=ProductImage.objects.filter(
            is_default=True,
            is_active=True,
            deleted_at__isnull=True,
        ),
        to_attr="_default_images",
    )


def get_customer_cart(customer):
    """
    The customer's current (active) cart. Never creates one: without an
    active cart the result is empty, with `id` None.
    """
    cart = get_active_cart(user=customer.user)
    items = []
    if cart is not None:
        items = list(
            cart.cart_items.filter(is_active=True)
            .select_related("product")
            .prefetch_related(
                _default_image_prefetch("product__images"),
                live_campaign_rows_prefetch(prefix="product__"),
            )
            .order_by("created_at", "id")
        )
    now = timezone.now()
    for item in items:
        item.unit_price = effective_price(item.product, now)
        item.line_total = item.unit_price * item.quantity

    return {
        "id": cart.id if cart else None,
        "updated_at": cart.updated_at if cart else None,
        "items": items,
        "total_quantity": sum(item.quantity for item in items),
        "subtotal": sum(
            (item.line_total for item in items), Decimal("0.00")
        ),
    }


def list_customer_wishlist(customer):
    """The customer's active wishlist items, newest first."""
    return (
        Wishlist.objects.filter(created_by=customer.user, is_active=True)
        .select_related("product")
        .prefetch_related(
            _default_image_prefetch("product__images"),
            live_campaign_rows_prefetch(prefix="product__"),
        )
        .order_by("-created_at", "-id")
    )
