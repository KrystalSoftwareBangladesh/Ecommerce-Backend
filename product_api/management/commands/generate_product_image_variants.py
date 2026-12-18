# product_api/management/commands/generate_product_image_variants.py
from django.core.management.base import BaseCommand, CommandError

from product_api.models import ProductImage
from product_api.services.product_image_variants import (
    build_product_image_variants,
)


class Command(BaseCommand):
    help = (
        "Create the small and medium copies of product images that do "
        "not have them yet. Idempotent: an image that already has a "
        "copy, or is no larger than the smallest size, is left alone "
        "unless --all is given."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Only count the images that would be processed.")
        parser.add_argument(
            "--all", action="store_true",
            help="Rebuild every active image, even ones that have copies.")
        parser.add_argument(
            "--limit", type=int,
            help="Only the first N images (by ID).")

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit is not None and limit < 1:
            raise CommandError("--limit must be a positive number.")

        images = ProductImage.objects.filter(is_active=True).exclude(
            image="").order_by("id")
        if not options["all"]:
            # Done = a copy exists, or the original is no larger than the
            # smallest size (width/height are stored at upload).
            from django.db.models import Q
            images = images.filter(
                Q(image_small__isnull=True) | Q(image_small=""),
                Q(width__gt=400) | Q(height__gt=400),
            )
        if limit:
            images = images[:limit]

        total = made = failed = 0
        for image in images.iterator(chunk_size=100):
            total += 1
            if options["dry_run"]:
                continue
            try:
                build_product_image_variants(image)
                made += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(f"Image {image.pk}: {exc}")

        label = "would be processed" if options["dry_run"] else "processed"
        self.stdout.write(self.style.SUCCESS(
            f"{total} image(s) {label}"
            + ("" if options["dry_run"] else f", {made} done, {failed} failed")
            + "."))
