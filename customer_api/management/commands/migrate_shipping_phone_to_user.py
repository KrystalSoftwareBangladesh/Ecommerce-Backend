# customer_api/management/commands/migrate_shipping_phone_to_user.py
import csv
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from customer_api.services.shipping_phone_migration import (
    NO_PHONE,
    READY,
    apply_plan,
    count_customers_without_phone,
    plan_shipping_phone_migration,
)

REPORT_FIELDS = [
    "status", "profile_id", "user_id", "email", "address_id",
    "address_phone", "new_phone", "candidates",
]


class Command(BaseCommand):
    help = (
        "For customers whose User.phone is empty, copy the phone of their "
        "newest usable shipping address onto User.phone (stored form, "
        "USER_PHONE_PATTERN_SETTINGS). Never overwrites a phone and leaves "
        "the addresses and CustomerProfile.phone alone. Safe to run again. "
        "Use --dry-run first."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing anything.",
        )
        parser.add_argument(
            "--report", type=str,
            help="Write a CSV of every customer that is not simply ready "
                 "(or every customer, with --report-all) to this path. "
                 "'candidates' is how many distinct usable phones the "
                 "customer's shipping addresses had: above 1, the newest "
                 "one was picked and is worth a look.",
        )
        parser.add_argument(
            "--report-all", action="store_true",
            help="Include the ready rows in the CSV report.",
        )

    def handle(self, *args, **options):
        without_phone = count_customers_without_phone()
        rows = plan_shipping_phone_migration()
        counts = Counter(row["status"] for row in rows)
        several = sum(
            1 for row in rows
            if row["status"] == READY and row["candidates"] > 1)

        self.stdout.write(f"Customers without a phone: {without_phone}")
        with_address = len(rows) - counts.get(NO_PHONE, 0)
        self.stdout.write(
            f"  with a shipping address that has a phone: {with_address}")
        for status, count in sorted(counts.items()):
            self.stdout.write(f"    {status}: {count}")
        if several:
            self.stdout.write(
                f"  {several} ready customer(s) had several different "
                "usable shipping phones (the newest was picked).")

        if options["report"]:
            self._write_report(rows, options)

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING(
                f"Dry run: {counts.get(READY, 0)} user(s) would get a "
                "phone. Nothing was written."
            ))
            return

        updated = apply_plan(rows)
        self.stdout.write(self.style.SUCCESS(
            f"Updated {updated} user(s). "
            f"Skipped {len(rows) - counts.get(READY, 0)}."
        ))

    def _write_report(self, rows, options):
        wanted = [
            row for row in rows
            if options["report_all"] or row["status"] != READY
        ]
        try:
            with open(options["report"], "w", newline="",
                      encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=REPORT_FIELDS)
                writer.writeheader()
                writer.writerows(
                    {key: row[key] for key in REPORT_FIELDS}
                    for row in wanted
                )
        except OSError as exc:
            raise CommandError(f"Could not write the report: {exc}")
        self.stdout.write(
            f"Report: {len(wanted)} row(s) -> {options['report']}"
        )
