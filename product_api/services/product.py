# product_api/services/product.py
from product_api.services.pricing import live_campaign_rows_prefetch
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import (
    F, Sum, Count, Prefetch, Avg, Q, Exists, OuterRef, Value, BooleanField,
    IntegerField,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import NotFound
from datetime import timedelta

from EcommerceBackend.core.choices import ModerationStatus, CartStatus
from product_api.models import ProductImage, Product, ProductVariant

from .product_image import set_product_image_resolution
from sale_api.models import SaleItem, SaleStatus


DEFAULT_VARIANT_SKU_PREFIX = 'P-'


def get_storefront_product_queryset(*, user):
    """
    Return the base, storefront-visible Product queryset with the
    annotations and prefetches ``ProductListSerializer`` /
    ``ProductDetailSerializer`` rely on (default image, origin/brand,
    rating summary, and - for an authenticated user - wishlist/cart
    membership). Shared by ``ProductViewSet`` and any other consumer
    that needs the same storefront product listing (e.g. System
    Builder's per-step eligible product list).
    """
    default_image_qs = ProductImage.objects.filter(
        is_default=True, is_active=True, deleted_at__isnull=True,
    ).only('id', 'image', 'alt_text', 'display_order', 'is_default',
           'created_at')

    queryset = (
        Product.objects.filter(is_active=True)
        .select_related("origin", "brand")
        .prefetch_related(
            "categories",
            live_campaign_rows_prefetch(),
            Prefetch(
                "images",
                queryset=default_image_qs,
                to_attr="_default_images",
            ),
        )
        .annotate(
            average_rating=Avg(
                "reviews__rating",
                filter=Q(
                    reviews__is_active=True,
                    reviews__status=ModerationStatus.APPROVED,
                ),
            ),
            total_reviews=Count(
                "reviews",
                filter=Q(
                    reviews__is_active=True,
                    reviews__status=ModerationStatus.APPROVED,
                ),
                distinct=True,
            ),
        )
    )
    if user is not None and user.is_authenticated:
        from wishlist_api.models import Wishlist
        from cart_api.models import CartItem

        queryset = queryset.annotate(
            wishlist=Exists(
                Wishlist.objects.filter(
                    product=OuterRef("pk"),
                    created_by=user,
                    is_active=True,
                )
            ),
            in_cart=Exists(
                CartItem.objects.filter(
                    product=OuterRef("pk"),
                    cart__created_by=user,
                    cart__status=CartStatus.ACTIVE,
                    cart__is_active=True,
                    is_active=True,
                )
            ),
        )
    else:
        queryset = queryset.annotate(
            wishlist=Value(False, output_field=BooleanField()),
            in_cart=Value(False, output_field=BooleanField()),
        )
    return queryset


def _get_next_display_order(product):
    last_image = (
        ProductImage.objects.filter(product=product, is_active=True)
        .order_by('-display_order', '-created_at', '-id')
        .first()
    )
    if last_image is None:
        return 1
    return last_image.display_order + 1


def upload_product_image(
    product,
    image_file,
    alt_text='',
    created_by=None,
    updated_by=None,
):
    """Create a new product image and assign its initial ordering/defaults."""
    if product is None:
        raise ValidationError('A product is required to upload an image.')
    if image_file is None:
        raise ValidationError('An image file is required.')

    with transaction.atomic():
        is_first_image = not ProductImage.objects.filter(
            product=product,
            is_active=True,
        ).exists()

        image = ProductImage.objects.create(
            product=product,
            image=image_file,
            alt_text=alt_text,
            display_order=_get_next_display_order(product),
            is_default=is_first_image,
            created_by=created_by,
            updated_by=updated_by,
        )
        set_product_image_resolution(image)

        return image


def replace_product_image(image_instance, new_image_file, updated_by=None):
    """Replace the uploaded file while preserving image metadata and flags."""
    if image_instance is None:
        raise ValidationError('A product image is required.')
    if new_image_file is None:
        raise ValidationError('A replacement image file is required.')

    with transaction.atomic():
        image_instance.image = new_image_file
        image_instance.updated_by = updated_by
        image_instance.save()
        set_product_image_resolution(image_instance)
        return image_instance


def set_product_image_default(image_instance, updated_by=None):
    """Set requested image as default and clear previous default."""
    if image_instance is None:
        raise ValidationError('A product image is required.')
    if not image_instance.is_active:
        raise ValidationError('Only active images can be marked as default.')

    with transaction.atomic():
        active_images = list(
            ProductImage.objects.select_for_update().filter(
                product=image_instance.product,
                is_active=True,
            ).order_by('display_order', 'created_at', 'id')
        )

        if not active_images:
            raise ValidationError('No active images are available.')

        for image in active_images:
            if image.pk != image_instance.pk and image.is_default:
                image.is_default = False
                image.updated_by = updated_by
                image.save(
                    update_fields=['is_default', 'updated_by', 'updated_at']
                )

        image_instance.is_default = True
        image_instance.updated_by = updated_by
        image_instance.save(
            update_fields=['is_default', 'updated_by', 'updated_at']
        )

        return image_instance


def reorder_product_images(
    product,
    image_id,
    new_display_order,
    updated_by=None,
):
    """Reorder product images using zero-based display order."""
    if product is None:
        raise ValidationError('A product is required to reorder images.')

    if new_display_order is None:
        raise ValidationError('A new display order is required.')

    if new_display_order < 0:
        raise ValidationError(
            'Display order must be greater than or equal to 0.'
        )

    with transaction.atomic():
        images = list(
            ProductImage.objects.select_for_update().filter(
                product=product,
                is_active=True,
            ).order_by('display_order', 'created_at', 'id')
        )

        target_image = next(
            (image for image in images if image.pk == image_id),
            None,
        )

        if target_image is None:
            raise ValidationError('The requested image was not found.')

        images.remove(target_image)

        new_position = min(
            max(new_display_order, 0),
            len(images),
        )

        images.insert(new_position, target_image)

        for index, image in enumerate(images):
            # Every image belongs to ``product``; reuse it so serialising
            # the result does not load the relation once per image.
            image.product = product
            image.display_order = index
            image.updated_by = updated_by
            image.save(
                update_fields=[
                    'display_order',
                    'updated_by',
                    'updated_at',
                ]
            )

        return images


def get_product_categories(*, product_ids=None, slugs=None):
    """
    Categories assigned to each requested active product.

    Look products up by ``product_ids`` or by ``slugs`` (the caller
    gives exactly one). The result keeps request order, one entry per
    key: ``{product_id, product_slug, categories}`` with ``categories``
    a queryset-backed iterable that is empty for an uncategorised
    product. Raises ``NotFound`` if any requested product is unknown or
    inactive.
    """
    if product_ids is not None:
        keys = product_ids
        lookup = {'pk__in': keys}
        key_attr = 'pk'
    else:
        keys = slugs
        lookup = {'slug__in': keys}
        key_attr = 'slug'

    products = Product.objects.filter(
        is_active=True, **lookup
    ).prefetch_related('categories')

    found = {getattr(product, key_attr): product for product in products}
    if len(found) != len(keys):
        raise NotFound('Product not found.')

    return [
        {
            'product_id': found[key].pk,
            'product_slug': found[key].slug,
            'categories': found[key].categories.all(),
        }
        for key in keys
    ]


def increment_product_view_count(*, product: Product) -> None:
    Product.objects.filter(
        pk=product.pk,
        is_active=True,
        deleted_at__isnull=True,
    ).update(
        view_count=F("view_count") + 1,
    )


def _default_variant_sku(product):
    """
    Return an unused SKU for the product's default variant.

    The base form is ``P-<product id>``. Should a staff-entered variant
    already use that SKU (compared case-insensitively, as the product
    serializer does), a numeric suffix is appended.
    """
    base = f"{DEFAULT_VARIANT_SKU_PREFIX}{product.pk}"
    sku = base
    suffix = 2
    while ProductVariant.objects.filter(
        sku__iexact=sku, is_active=True,
    ).exists():
        sku = f"{base}-{suffix}"
        suffix += 1
    return sku


def get_or_create_default_variant(*, product):
    """
    Return the product's active variant, creating a default one when
    the product has none.

    Sales, reservations and the inventory ledger are keyed by
    ``ProductVariant``, but imported catalogue products carry no
    variants. The default variant (SKU ``P-<product id>``, no colour or
    size) lets such a product be sold without changing those ledgers.

    The product row is locked so two concurrent checkouts cannot create
    two default variants; callers must run inside a transaction. If an
    active variant appears while waiting for the lock, that variant is
    returned instead.
    """
    if product is None:
        raise ValidationError('A product is required.')

    with transaction.atomic():
        locked_product = (
            Product.objects.select_for_update().get(pk=product.pk)
        )
        existing = (
            locked_product.variants.filter(
                is_active=True, deleted_at__isnull=True,
            )
            .order_by('sku', 'pk')
            .first()
        )
        if existing is not None:
            return existing
        return ProductVariant.objects.create(
            product=locked_product,
            sku=_default_variant_sku(locked_product),
        )


def soft_delete_product(product, deleted_by=None):
    """Soft delete a product and all its active images."""

    if product is None:
        raise ValidationError('A product is required.')

    with transaction.atomic():
        now = timezone.now()

        # Soft delete the product.
        product.is_active = False
        product.save(update_fields=['is_active', 'updated_at'])

        # Soft delete all active images belonging to the product.
        ProductImage.objects.filter(
            product=product,
            is_active=True,
            deleted_at__isnull=True,
        ).update(
            is_active=False,
            deleted_at=now,
            updated_by=deleted_by,
            updated_at=now,
        )

        return product


def get_top_selling_products(days, request=None):
    """Return the top five selling products for the given period."""

    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    rows = (
        SaleItem.objects.filter(
            sale__is_active=True,
            sale__sale_date__gte=start_date,
            sale__sale_date__lte=end_date,
            product_variant__product__is_active=True,
        )
        .exclude(
            sale__status__in=[
                SaleStatus.CANCELLED,
                SaleStatus.RETURNED,
            ],
        )
        .order_by()
        .values(
            'product_variant__product_id',
            'product_variant__product__name',
            'product_variant__product__slug',
        )
        .annotate(
            sold_units=Sum('quantity'),
            order_count=Count('sale_id', distinct=True),
        )
        .order_by(
            '-sold_units',
            'product_variant__product_id',
        )[:5]
    )

    rows = list(rows)

    product_ids = [
        row['product_variant__product_id']
        for row in rows
    ]

    images = ProductImage.objects.filter(
        product_id__in=product_ids,
        is_default=True,
        is_active=True,
        deleted_at__isnull=True,
    ).only('product_id', 'image')

    image_map = {
        image.product_id: image
        for image in images
    }

    products = []

    for row in rows:
        product_id = row['product_variant__product_id']
        image = image_map.get(product_id)

        default_image = None
        if image and image.image:
            image_url = image.image.url
            default_image = (
                request.build_absolute_uri(image_url)
                if request else image_url
            )

        products.append({
            'product_name': row['product_variant__product__name'],
            'slug': row['product_variant__product__slug'],
            'default_image': default_image,
            'sold_units': row['sold_units'],
            'order_count': row['order_count'],
        })

    return {
        'period': {
            'days': days,
            'start_date': start_date,
            'end_date': end_date,
        },
        'products': products,
    }


def get_restock_insight(days, cover_days=7):
    """
    Products at risk of stocking out: high recent sales velocity against
    low current stock-on-hand. A plain rule-based threshold (sold units
    per day vs. stock on hand) -- not a prediction or ML recommendation.

    A product is "at risk" when its estimated days of stock remaining,
    at its own recent sales rate, is below ``cover_days``. Products with
    no sales in the window are not flagged (no velocity to project from).
    """

    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    sold_rows = (
        SaleItem.objects.filter(
            sale__is_active=True,
            sale__sale_date__gte=start_date,
            sale__sale_date__lte=end_date,
            product_variant__product__is_active=True,
        )
        .exclude(
            sale__status__in=[
                SaleStatus.CANCELLED,
                SaleStatus.RETURNED,
            ],
        )
        .order_by()
        .values(
            'product_variant__product_id',
            'product_variant__product__name',
            'product_variant__product__slug',
        )
        .annotate(sold_units=Sum('quantity'))
    )

    sold_rows = list(sold_rows)
    product_ids = [
        row['product_variant__product_id']
        for row in sold_rows
    ]

    stock_rows = (
        ProductVariant.objects.filter(
            product_id__in=product_ids,
            is_active=True,
        )
        .order_by()
        .values('product_id')
        .annotate(
            current_stock=Coalesce(
                Sum(
                    'movements__quantity',
                    filter=Q(movements__is_active=True),
                ),
                Value(0),
                output_field=IntegerField(),
            )
        )
    )
    stock_map = {
        row['product_id']: row['current_stock']
        for row in stock_rows
    }

    at_risk = []
    for row in sold_rows:
        sold_units = row['sold_units'] or 0
        if sold_units <= 0:
            continue

        product_id = row['product_variant__product_id']
        current_stock = stock_map.get(product_id, 0)
        daily_velocity = sold_units / days
        days_of_cover = current_stock / daily_velocity

        if days_of_cover >= cover_days:
            continue

        at_risk.append({
            'product_name': row['product_variant__product__name'],
            'slug': row['product_variant__product__slug'],
            'sold_units': sold_units,
            'current_stock': current_stock,
            'days_of_cover': round(days_of_cover, 1),
        })

    at_risk.sort(key=lambda item: item['days_of_cover'])

    return {
        'period': {
            'days': days,
            'start_date': start_date,
            'end_date': end_date,
        },
        'cover_days': cover_days,
        'products': at_risk[:10],
    }
