# product_api/services/product_image_variants.py
import logging
from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# Field name -> longest side in pixels.
VARIANT_SIZES = {
    "image_small": 400,
    "image_medium": 800,
}
WEBP_QUALITY = 82


def _render(source, longest_side):
    """WebP bytes of `source` (a loaded PIL image) fitted to the size."""
    image = source.copy()
    image.thumbnail(
        (longest_side, longest_side), Image.Resampling.LANCZOS
    )
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert(
            "RGBA" if "transparency" in image.info else "RGB"
        )
    output = BytesIO()
    image.save(output, format="WEBP", quality=WEBP_QUALITY, method=4)
    return output.getvalue()


def build_product_image_variants(product_image):
    """
    (Re)create the small and medium copies of a product image from its
    original and save them. A source whose longest side is not larger
    than a size gets no file for it (the field is cleared; the API then
    falls back to the original). Returns the field names that now hold a
    file. Old copies are deleted after the commit.
    """
    storage = product_image.image.storage
    old_names = [
        getattr(product_image, field).name
        for field in VARIANT_SIZES
        if getattr(product_image, field)
    ]

    with product_image.image.open("rb") as original:
        with Image.open(original) as opened:
            source = ImageOps.exif_transpose(opened)
            source.load()
    longest = max(source.size)

    made = []
    stem = Path(product_image.image.name).stem
    for field, size in VARIANT_SIZES.items():
        target = getattr(product_image, field)
        if longest <= size:
            target.name = None
            continue
        target.save(
            f"{stem}_{size}.webp",
            ContentFile(_render(source, size)),
            save=False,
        )
        made.append(field)

    product_image.save(update_fields=list(VARIANT_SIZES))

    new_names = {
        getattr(product_image, field).name
        for field in VARIANT_SIZES
        if getattr(product_image, field)
    }
    stale = [name for name in old_names if name not in new_names]
    if stale:
        def delete_stale():
            for name in stale:
                try:
                    storage.delete(name)
                except Exception:
                    logger.warning("Could not delete %s", name)

        transaction.on_commit(delete_stale)
    return made


def refresh_product_image_variants(product_image):
    """
    `build_product_image_variants` that never raises: a failure to make
    the smaller copies must not fail an upload (the original is served).
    """
    try:
        return build_product_image_variants(product_image)
    except Exception:
        logger.exception(
            "Could not create image variants for product image %s",
            product_image.pk,
        )
        return []
