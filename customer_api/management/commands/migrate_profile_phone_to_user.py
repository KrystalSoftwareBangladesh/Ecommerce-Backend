# customer_api/management/commands/migrate_profile_phone_to_user.py
import csv
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from customer_api.services.profile_phone_migration import (
    READY,
    apply_plan,
    plan_profile_phone_migration,
)

REPORT_FIELDS = [
    "status", "profile_id", "user_id", "email", "profile_phone",
    "user_phone", "new_phone",
]


class Command(BaseCommand):
    help = (
        "Copy CustomerProfile.phone onto User.phone in the stored form "
        "(USER_PHONE_PATTERN_SETTINGS). Only fills users that have no "
        "phone, never overwrites, and leaves CustomerProfile.phone alone. "
        "Safe to run again. Use --dry-run first."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing anything.",
        )
        parser.add_argument(
            "--report", type=str,
            help="Write a CSV of every profile that is not simply ready "
                 "(or every profile, with --report-all) to this path.",
        )
        parser.add_argument(
            "--report-all", action="store_true",
            help="Include the ready rows in the CSV report.",
        )

    def handle(self, *args, **options):
        rows = plan_profile_phone_migration()
        counts = Counter(row["status"] for row in rows)

        self.stdout.write(f"Profiles with a phone: {len(rows)}")
        for status, count in sorted(counts.items()):
            self.stdout.write(f"  {status}: {count}")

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
            with open(options["report"], "w", newline="") as handle:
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
