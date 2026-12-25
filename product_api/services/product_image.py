# product_api/services/product_image.py
import uuid

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from PIL import Image, ImageOps

import logging

from product_api.models import ProductImage
from product_api.services.product_image_variants import (
    refresh_product_image_variants,
)
from product_api.utils import optimize_image_file


logger = logging.getLogger(__name__)


def _get_active_images(product):
    return list(
        ProductImage.objects.filter(product=product, is_active=True).order_by(
            'display_order', 'created_at', 'id'
        )
    )


def _reindex_display_order(product):
    images = _get_active_images(product)
    for index, image in enumerate(images, start=1):
        image.display_order = index
        image.save(update_fields=['display_order', 'updated_at'])


def read_image_dimensions(image_source):
    """
    Read (width, height) from an image file or field.

    The EXIF orientation is applied so the returned size matches the
    displayed size. This opens the image file and is meant for write
    time, not for request-time reads.
    """
    with Image.open(image_source) as image_file:
        image = ImageOps.exif_transpose(image_file)
        image.load()
        return image.size


def set_product_image_resolution(product_image, build_variants=True):
    """
    Compute and persist width/height from the stored image file. Every
    upload or replacement goes through here, so it also (re)creates the
    small and medium copies unless `build_variants` is False (the bulk
    resolution recalculation does not resize anything).
    """
    width, height = read_image_dimensions(product_image.image)
    product_image.width = width
    product_image.height = height
    product_image.save(update_fields=['width', 'height'])
    if build_variants:
        refresh_product_image_variants(product_image)
    return product_image


def get_product_image_dimensions(product_image):
    """Return the stored (width, height) of a product image."""
    return product_image.width, product_image.height


def get_product_image_flags(product_image):
    """Return derived flags for a product image."""
    return {
        'is_high_resolution': is_product_image_high_resolution(
            product_image
        ),
        'is_ratio_mismatch': is_product_image_ratio_mismatch(
            product_image
        ),
    }


def is_product_image_high_resolution(product_image):
    """Return True when width or height is greater than 500 pixels."""
    return product_image.width > 500 or product_image.height > 500


def is_product_image_ratio_mismatch(product_image):
    """Return True when the image is not square."""
    return product_image.width != product_image.height


def get_product_image_summary(product_images):
    """
    Return summary statistics aggregated from the stored width/height
    columns, without opening any image file.
    """
    return product_images.aggregate(
        total_products=Count('product', distinct=True),
        total_product_images=Count('id'),
        high_resolution_images=Count(
            'id',
            filter=Q(width__gt=500) | Q(height__gt=500),
        ),
        ratio_mismatch_images=Count(
            'id',
            filter=~Q(width=F('height')),
        ),
    )


def recalculate_product_image_resolution(product_images):
    """
    Recompute width/height for every supplied image, counting any whose
    file cannot be read as failed.
    """
    total = 0
    updated = 0
    failed = 0

    for product_image in product_images.iterator(chunk_size=100):
        total += 1
        try:
            set_product_image_resolution(
                product_image, build_variants=False
            )
        except Exception:
            logger.exception(
                'Failed to recalculate resolution for product '
                'image ID %s',
                product_image.id,
            )
            failed += 1
        else:
            updated += 1

    return {
        'total': total,
        'updated': updated,
        'failed': failed,
    }


def optimize_product_image(image_instance, updated_by=None):
    """
    Optimize a product image by limiting its largest dimension
    to 500px while preserving its aspect ratio.
    """
    if image_instance is None:
        raise ValidationError(
            'A product image is required.'
        )

    if not image_instance.image:
        raise ValidationError(
            'Product image file is missing.'
        )

    image_field = image_instance.image
    original_name = image_field.name
    original_size = image_field.size

    with image_field.open('rb') as original_file:
        optimized_file, metadata = optimize_image_file(
            original_file,
            max_dimension=500,
        )

    if optimized_file.size >= original_size:
        optimized_file.close()
        return {
            'optimized': False,
            'message': 'Image is already optimized or cannot be reduced further.',  # noqa
            **metadata,
        }

    storage = image_field.storage

    try:
        with transaction.atomic():
            image_instance.image.save(
                original_name,
                optimized_file,
                save=False,
            )

            image_instance.width = (
                metadata['optimized_dimensions']['width']
            )
            image_instance.height = (
                metadata['optimized_dimensions']['height']
            )
            image_instance.updated_by = updated_by

            image_instance.save(
                update_fields=[
                    'image',
                    'width',
                    'height',
                    'updated_by',
                    'updated_at',
                ]
            )
            # The original changed: refresh its small and medium copies.
            refresh_product_image_variants(image_instance)

            new_name = image_instance.image.name

            transaction.on_commit(
                lambda: storage.delete(original_name)
                if original_name != new_name
                else None
            )

    except Exception:
        optimized_file.close()
        raise

    optimized_file.close()

    return {
        'optimized': True,
        **metadata,
    }


_OPTIMIZE_RUN_TTL = 7 * 24 * 60 * 60


def _optimize_run_key(run_id, field):
    return f'product-image-optimize:{run_id}:{field}'


def _optimize_result_key(run_id, image_id):
    return f'product-image-optimize:{run_id}:result:{image_id}'


def start_product_image_optimize_run(image_ids):
    """Create cache-backed progress tracking for one async
    bulk-optimize run."""
    run_id = uuid.uuid4().hex
    cache.set(
        _optimize_run_key(run_id, 'total'),
        len(image_ids),
        _OPTIMIZE_RUN_TTL,
    )
    cache.set(_optimize_run_key(run_id, 'processed'), 0, _OPTIMIZE_RUN_TTL)
    cache.set(_optimize_run_key(run_id, 'optimized'), 0, _OPTIMIZE_RUN_TTL)
    cache.set(_optimize_run_key(run_id, 'skipped'), 0, _OPTIMIZE_RUN_TTL)
    cache.set(_optimize_run_key(run_id, 'failed'), 0, _OPTIMIZE_RUN_TTL)
    cache.set(_optimize_run_key(run_id, 'not_found'), 0, _OPTIMIZE_RUN_TTL)
    cache.set(
        _optimize_run_key(run_id, 'ids'),
        list(image_ids),
        _OPTIMIZE_RUN_TTL,
    )
    return run_id


def record_product_image_optimize_result(run_id, result):
    """Store one image's optimize result and update run counters."""
    cache.set(
        _optimize_result_key(run_id, result['id']),
        result,
        _OPTIMIZE_RUN_TTL,
    )

    for field in ('processed', result['status']):
        key = _optimize_run_key(run_id, field)

        if cache.add(key, 1, _OPTIMIZE_RUN_TTL) is False:
            cache.incr(key)

    return result


def get_product_image_optimize_run(run_id):
    total = cache.get(_optimize_run_key(run_id, 'total'))

    if total is None:
        return None

    processed = cache.get(_optimize_run_key(run_id, 'processed'), 0)
    image_ids = cache.get(_optimize_run_key(run_id, 'ids'), [])
    results = cache.get_many([
        _optimize_result_key(run_id, image_id)
        for image_id in image_ids
    ])

    return {
        'run_id': run_id,
        'total': total,
        'processed': processed,
        'optimized': cache.get(_optimize_run_key(run_id, 'optimized'), 0),
        'skipped': cache.get(_optimize_run_key(run_id, 'skipped'), 0),
        'failed': cache.get(_optimize_run_key(run_id, 'failed'), 0),
        'not_found': cache.get(_optimize_run_key(run_id, 'not_found'), 0),
        'completed': processed >= total,
        'results': [
            results[_optimize_result_key(run_id, image_id)]
            for image_id in image_ids
            if _optimize_result_key(run_id, image_id) in results
        ],
    }


def bulk_optimize_product_images(image_ids, updated_by=None):
    """
    Optimize multiple product images independently.

    Images that already satisfy the dimension limit are skipped.
    Individual failures do not interrupt the remaining images.
    """
    images = ProductImage.objects.filter(
        id__in=image_ids,
        is_active=True,
        deleted_at__isnull=True,
    ).in_bulk()

    results = []

    for image_id in image_ids:
        image_instance = images.get(image_id)

        if image_instance is None:
            results.append({
                'id': image_id,
                'status': 'not_found',
                'message': 'Product image not found.',
            })
            continue

        try:
            if not image_instance.image:
                raise ValidationError('Image file is missing.')

            with image_instance.image.open('rb') as image_file:
                with Image.open(image_file) as source:
                    image = ImageOps.exif_transpose(source)
                    width, height = image.size

            if max(width, height) <= 500:
                results.append({
                    'id': image_id,
                    'status': 'skipped',
                    'message': 'Image dimensions are already within the limit.',    # noqa
                    'original_dimensions': {
                        'width': width,
                        'height': height,
                    },
                    'optimized_dimensions': {
                        'width': width,
                        'height': height,
                    },
                })
                continue

            result = optimize_product_image(
                image_instance=image_instance,
                updated_by=updated_by,
            )

            results.append({
                'id': image_id,
                'status': 'optimized',
                **result,
            })

        except ValidationError as exc:
            results.append({
                'id': image_id,
                'status': 'failed',
                'message': ' '.join(exc.messages),
            })

        except Exception:
            logger.exception(
                'Failed to optimize product image ID %s',
                image_id,
            )

            results.append({
                'id': image_id,
                'status': 'failed',
                'message': 'An unexpected error occurred during optimization.',
            })

    return {
        'total': len(image_ids),
        'optimized': sum(
            item['status'] == 'optimized' for item in results
        ),
        'skipped': sum(
            item['status'] == 'skipped' for item in results
        ),
        'failed': sum(
            item['status'] == 'failed' for item in results
        ),
        'not_found': sum(
            item['status'] == 'not_found' for item in results
        ),
        'results': results,
    }


def soft_delete_product_image(image_instance, deleted_by=None):
    """Soft delete an image and assign a new default if needed."""
    if image_instance is None:
        raise ValidationError('A product image is required.')

    with transaction.atomic():
        image_instance.updated_by = deleted_by
        image_instance.is_active = False
        image_instance.deleted_at = timezone.now()
        image_instance.save(
            update_fields=[
                'is_active',
                'deleted_at',
                'updated_by',
                'updated_at',
            ]
        )

        if image_instance.is_default:
            remaining_images = list(
                ProductImage.objects.select_for_update().filter(
                    product=image_instance.product,
                    is_active=True,
                ).order_by('display_order', 'created_at', 'id')
            )
            if remaining_images:
                next_default = remaining_images[0]
                next_default.is_default = True
                next_default.updated_by = deleted_by
                next_default.save(
                    update_fields=[
                        'is_default',
                        'updated_by',
                        'updated_at',
                    ]
                )

        _reindex_display_order(image_instance.product)

        return image_instance


def bulk_upload_product_images(
    product,
    images_data,
    created_by=None,
    updated_by=None,
):
    """Create multiple product images atomically."""
    if product is None:
        raise ValidationError(
            'A product is required to upload images.'
        )

    if not images_data:
        raise ValidationError(
            'At least one image is required.'
        )

    with transaction.atomic():
        existing_images = list(
            ProductImage.objects.select_for_update().filter(
                product=product,
                is_active=True,
            ).order_by(
                'display_order',
                'created_at',
                'id',
            )
        )

        has_existing_default = any(
            image.is_default
            for image in existing_images
        )

        next_display_order = (
            max(
                (
                    image.display_order
                    for image in existing_images
                ),
                default=-1,
            )
            + 1
        )

        created_images = []

        explicitly_default = next(
            (
                item
                for item in images_data
                if item.get('is_default', False)
            ),
            None,
        )

        for index, item in enumerate(images_data):
            display_order = item.get('display_order')

            if display_order is None:
                display_order = next_display_order + index

            alt_text = item.get('alt_text') or product.name

            image = ProductImage.objects.create(
                product=product,
                image=item['image'],
                alt_text=alt_text,
                display_order=display_order,
                is_default=False,
                created_by=created_by,
                updated_by=updated_by,
            )
            set_product_image_resolution(image)

            created_images.append(image)

        #
        # Explicit default image.
        #
        if explicitly_default is not None:
            default_index = images_data.index(explicitly_default)

            default_image = created_images[default_index]

            ProductImage.objects.filter(
                product=product,
                is_active=True,
                is_default=True,
            ).exclude(
                pk=default_image.pk,
            ).update(
                is_default=False,
                updated_by=updated_by,
            )

            default_image.is_default = True
            default_image.updated_by = updated_by
            default_image.save(
                update_fields=[
                    'is_default',
                    'updated_by',
                    'updated_at',
                ]
            )

        #
        # No explicit default.
        #
        elif not has_existing_default:
            first_image = created_images[0]

            first_image.is_default = True
            first_image.updated_by = updated_by
            first_image.save(
                update_fields=[
                    'is_default',
                    'updated_by',
                    'updated_at',
                ]
            )

        return created_images


#
# Asynchronous resolution-recalculation run tracking. A run is split
# into batches (each one Celery task); counters live in the default
# cache and expire after a week.
#
RECALC_BATCH_SIZE = 1000

_RECALC_RUN_TTL = 7 * 24 * 60 * 60


def _recalc_run_key(run_id, field):
    return f'product-image-recalc:{run_id}:{field}'


def start_product_image_recalc_run(total):
    """Create run counters and return the new run ID."""
    run_id = uuid.uuid4().hex

    for field, value in (
        ('total', total),
        ('processed', 0),
        ('updated', 0),
        ('failed', 0),
    ):
        cache.set(
            _recalc_run_key(run_id, field),
            value,
            _RECALC_RUN_TTL,
        )

    return run_id


def record_product_image_recalc_batch(
    run_id, processed, updated, failed
):
    """Add one finished batch's counts to the run counters."""
    for field, value in (
        ('processed', processed),
        ('updated', updated),
        ('failed', failed),
    ):
        key = _recalc_run_key(run_id, field)
        cache.add(key, 0, _RECALC_RUN_TTL)
        cache.incr(key, value)


def get_product_image_recalc_run(run_id):
    """Return the run's progress counters, or None if unknown."""
    if not run_id:
        return None

    total = cache.get(_recalc_run_key(run_id, 'total'))
    if total is None:
        return None

    processed = cache.get(_recalc_run_key(run_id, 'processed'), 0)
    updated = cache.get(_recalc_run_key(run_id, 'updated'), 0)
    failed = cache.get(_recalc_run_key(run_id, 'failed'), 0)

    return {
        'run_id': run_id,
        'total': total,
        'processed': processed,
        'updated': updated,
        'failed': failed,
        'completed': processed >= total,
    }


def thumbnail_images_prefetch(lookup='images'):
    """
    A `Prefetch` of a product's active images, default one first, so
    `get_product_thumbnail_url` costs no query.
    """
    return Prefetch(
        lookup,
        queryset=ProductImage.objects.filter(
            is_active=True, deleted_at__isnull=True,
        ).order_by('-is_default', 'display_order', 'created_at'),
    )


def get_product_thumbnail_url(product, request=None):
    """
    Absolute URL of the product's default image (else its first image),
    preferring the small derived copy; `None` when it has no image.
    Reads `product.images`, so prefetch it with `thumbnail_images_prefetch`.
    """
    images = [
        image for image in product.images.all()
        if image.is_active and image.deleted_at is None
    ]
    if not images:
        return None
    images.sort(
        key=lambda image: (
            not image.is_default, image.display_order, image.created_at,
        )
    )
    file = images[0].image_small or images[0].image
    if not file:
        return None
    url = file.url
    if request is not None and not url.startswith(('http://', 'https://')):
        return request.build_absolute_uri(url)
    return url
