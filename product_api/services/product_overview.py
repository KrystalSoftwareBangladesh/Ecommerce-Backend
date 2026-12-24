# product_api/services/product_overview.py
"""Catalog overview figures for the admin products page (issue #914)."""
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from category_api.models import Category
from product_api.models import Product, ProductImage

from .product import get_top_selling_products

BEST_SELLER_DAYS = 30


def product_has_image():
    """An active, non-deleted image exists (the rule behind ``no_image``)."""
    return Exists(ProductImage.objects.filter(
        product=OuterRef('pk'), is_active=True, deleted_at__isnull=True,
    ))


def product_has_category():
    """A non-deleted category exists (the rule behind ``no_category``)."""
    return Exists(Product.categories.through.objects.filter(
        product_id=OuterRef('pk'),
        category__in=Category.objects.filter(deleted_at__isnull=True),
    ))


def get_product_overview(
    *, include_reviews=False, include_questions=False,
    include_best_seller=False, now=None,
):
    """
    Counts over the whole catalog (active products), computed without any
    stock figure (stock is not tracked in real time):

    - ``total`` and ``new_last_30_days`` (by ``created_at``);
    - ``available``: not manually out of stock and not upcoming;
      ``out_of_stock`` is the manual ``is_out_of_stock`` flag only;
      ``upcoming`` is ``is_upcoming``;
    - ``zero_price``: price 0, upcoming products excluded (the same rule as
      the ``is_zero`` list filter, so no hidden upcoming price is probed);
    - ``needs_attention``: products with no active image, no category or
      no brand, with the three counts that make it up;
    - ``no_warranty``: an empty warranty, the rule behind the
      ``has_warranty=false`` list filter. Reported on its own and not part
      of ``needs_attention`` (almost every product has none yet, so it
      would hide the other problems);
    - ``pending_reviews`` / ``unanswered_questions`` / ``best_seller_30d``
      are only computed when the caller may see them, else ``None``.
    """
    now = now or timezone.now()
    products = Product.objects.filter(is_active=True)

    has_image = product_has_image()
    has_category = product_has_category()
    annotated = products.annotate(
        _has_image=has_image, _has_category=has_category,
    )
    no_image = Q(_has_image=False)
    no_category = Q(_has_category=False)
    no_brand = Q(brand__isnull=True)

    total = products.count()
    out_of_stock = products.filter(is_out_of_stock=True).count()
    upcoming = products.filter(is_upcoming=True).count()
    available = products.filter(
        is_out_of_stock=False, is_upcoming=False).count()

    result = {
        'total': total,
        'new_last_30_days': products.filter(
            created_at__gte=now - timedelta(days=30)).count(),
        'available': available,
        'out_of_stock': out_of_stock,
        'upcoming': upcoming,
        'zero_price': products.filter(
            current_selling_price=0, is_upcoming=False).count(),
        'needs_attention': annotated.filter(
            no_image | no_category | no_brand).count(),
        'no_image': annotated.filter(no_image).count(),
        'no_category': annotated.filter(no_category).count(),
        'no_brand': products.filter(no_brand).count(),
        'no_warranty': products.filter(warranty='').count(),
        'pending_reviews': None,
        'unanswered_questions': None,
        'best_seller_30d': None,
    }

    if include_reviews:
        from EcommerceBackend.core.choices import ModerationStatus
        from review_api.models import Review
        result['pending_reviews'] = Review.objects.filter(
            is_active=True, status=ModerationStatus.PENDING,
            product__is_active=True,
        ).count()

    if include_questions:
        from product_question_api.models import (
            ProductQuestion, ProductQuestionStatus,
        )
        result['unanswered_questions'] = ProductQuestion.objects.filter(
            is_active=True, status=ProductQuestionStatus.PENDING,
            product__is_active=True,
        ).count()

    if include_best_seller:
        top = get_top_selling_products(days=BEST_SELLER_DAYS)['products']
        if top:
            result['best_seller_30d'] = {
                'product_name': top[0]['product_name'],
                'slug': top[0]['slug'],
                'sold_units': top[0]['sold_units'],
            }

    return result
