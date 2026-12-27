# cart_api/services/cart.py
from django.db import transaction
from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from rest_framework.exceptions import ValidationError

import decimal

from EcommerceBackend.core.choices import CartStatus
from cart_api.models import Cart
from product_api.services.pricing import (
    effective_price, live_campaign_rows_prefetch,
)


def get_active_cart(*, user):
    """
    Return the user's active cart.

    Returns None if no active cart exists.
    """
    return Cart.objects.filter(
        created_by=user,
        status=CartStatus.ACTIVE,
        is_active=True,
    ).first()


@transaction.atomic
def get_or_create_active_cart(
    *,
    user,
    with_summary: bool = False,
):
    """
    Return the user's active cart.
    Create one if it does not exist.

    If `with_summary` is True, annotate the cart with:
    - total_items
    - total_quantity
    - subtotal
    """
    cart = get_active_cart(user=user)

    if cart is None:
        cart = Cart.objects.create(
            created_by=user,
            updated_by=user,
        )

    if not with_summary:
        return cart

    summary = (
        Cart.objects.filter(pk=cart.pk)
        .annotate(
            total_items=Count(
                "cart_items",
                filter=Q(cart_items__is_active=True),
            ),
            total_quantity=Coalesce(
                Sum(
                    "cart_items__quantity",
                    filter=Q(cart_items__is_active=True),
                ),
                # 0,
                Value(0)
            ),
        )
        .first()
    )
    summary.subtotal = get_cart_subtotal(summary)
    return summary


def get_cart_subtotal(cart, now=None):
    """
    The merchandise subtotal of ``cart``'s active items at each product's
    effective price (issue #955): a discount that applies now is charged.
    Worked out in Python with the same rule checkout uses, so a cart and
    the order made from it cannot differ by a rounding step.
    """
    now = now or timezone.now()
    subtotal = decimal.Decimal("0.00")
    for item in cart.cart_items.filter(is_active=True).select_related(
        "product"
    ).prefetch_related(live_campaign_rows_prefetch(now, "product__")):
        subtotal += (
            effective_price(item.product, now) * item.quantity
        )
    return subtotal


@transaction.atomic
def checkout_cart(
    *,
    cart,
    user,
):
    """
    Checkout an active cart.

    Business Rules
    --------------
    - Only active carts can be checked out.
    - Empty carts cannot be checked out.
    - A new cart is NOT created here.
      It will be created automatically when the user
      adds a product again.
    """

    if cart.status != CartStatus.ACTIVE:
        raise ValidationError(
            "Only active carts can be checked out."
        )

    if not cart.cart_items.filter(is_active=True).exists():
        raise ValidationError(
            "Cannot checkout an empty cart."
        )

    cart.status = CartStatus.CHECKED_OUT
    cart.updated_by = user

    cart.save(
        update_fields=[
            "status",
            "updated_by",
            "updated_at",
        ]
    )

    return cart


@transaction.atomic
def abandon_cart(
    *,
    cart,
    user,
):
    """
    Abandon an active cart.

    Business Rules
    --------------
    - Only active carts can be abandoned.
    """

    if cart.status != CartStatus.ACTIVE:
        raise ValidationError(
            "Only active carts can be abandoned."
        )

    cart.status = CartStatus.ABANDONED
    cart.updated_by = user

    cart.save(
        update_fields=[
            "status",
            "updated_by",
            "updated_at",
        ]
    )

    return cart
