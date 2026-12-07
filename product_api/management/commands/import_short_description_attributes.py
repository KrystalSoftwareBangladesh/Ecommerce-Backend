# product_api/management/commands/import_short_description_attributes.py
import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from product_api.models import Product
from product_api.services.attribute_import import (
    ShortDescriptionAttributeImport,
)


REPORT_FIELDS = [
    "attribute", "imported", "products", "distinct_values", "key_spellings",
    "sample_values",
]


class Command(BaseCommand):
    help = (
        "Import product attributes from the 'Key: Value' bullets of "
        "short_description. Additive and idempotent; creates "
        "specification-only attributes (is_filterable=False) and never "
        "changes short_description."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and report without writing anything.",
        )
        parser.add_argument(
            "--report",
            type=str,
            help="Write a CSV report (one row per attribute) to this path.",
        )
        parser.add_argument(
            "--category",
            type=int,
            help="Only products assigned to this category ID.",
        )
        parser.add_argument(
            "--min-products",
            type=int,
            default=1,
            help="Only import keys used by at least N products "
                 "(default 1: every key).",
        )
        parser.add_argument(
            "--limit",
            type=int,
            help="Only the first N products (by ID).",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]
        if limit is not None and limit < 1:
            raise CommandError("--limit must be a positive number.")
        if options["min_products"] < 1:
            raise CommandError("--min-products must be 1 or more.")

        products = Product.objects.filter(
            deleted_at__isnull=True
        ).exclude(short_description="").order_by("id")
        if options["category"] is not None:
            products = products.filter(categories__id=options["category"])
        if limit is not None:
            products = products[:limit]

        run = ShortDescriptionAttributeImport(
            dry_run=dry_run, min_products=options["min_products"]
        )
        rows = products.values_list("id", "short_description")
        for product_id, short_description in rows.iterator(chunk_size=500):
            run.collect(product_id, short_description)
        run.apply()

        if options["report"]:
            self._write_report(Path(options["report"]), run)
        self._print_summary(run, dry_run)

    def _write_report(self, path, run):
        try:
            with open(path, "w", encoding="utf-8", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=REPORT_FIELDS)
                writer.writeheader()
                writer.writerows(run.report_rows())
        except OSError as exc:
            raise CommandError(f"Cannot write report: {exc}")
        self.stdout.write(f"Report written to {path}")

    def _print_summary(self, run, dry_run):
        stats = run.stats
        prefix = "Would create" if dry_run else "Created"
        self.stdout.write("=" * 50)
        if dry_run:
            self.stdout.write(
                self.style.WARNING("DRY RUN: nothing was written.")
            )
        self.stdout.write(f"Products scanned: {run.products_seen}")
        self.stdout.write(
            f"Products with importable bullets: {len(run.product_pairs)}"
        )
        self.stdout.write(
            f"Products without importable bullets: "
            f"{run.products_without_pairs}"
        )
        self.stdout.write(f"Attribute keys: {len(run.key_products)}")
        self.stdout.write(self.style.SUCCESS(
            f"{prefix} attributes: {stats['attributes_created']}"
        ))
        self.stdout.write(self.style.SUCCESS(
            f"{prefix} values: {stats['values_created']}"
        ))
        self.stdout.write(self.style.SUCCESS(
            f"{prefix} product links: {stats['links_created']} "
            f"on {stats['products_updated']} products"
        ))
        self.stdout.write(
            f"Links already present: {stats['links_existing']}"
        )
        if run.min_products > 1:
            self.stdout.write(
                f"Pairs skipped by --min-products {run.min_products}: "
                f"{stats['pairs_below_min_products']}"
            )
        for reason, count in sorted(run.skipped.items()):
            top = ", ".join(
                f"{key} ({n})"
                for key, n in run.skipped_keys[reason].most_common(5)
            )
            self.stdout.write(f"Skipped {reason}: {count}  [{top}]")
