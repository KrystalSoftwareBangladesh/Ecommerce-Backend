# sale_api/management/commands/import_orders.py
"""
Import historical orders from the legacy WooCommerce store
(resources/orders.json, built by scripts/export_woocommerce_orders.py),
into Sale/SaleItem (issue #747).

Requires import_users and import_products to have already been run:
registered customers are matched by User.legacy_id, and products by
Product.legacy_id.

Safe to re-run: an order already imported (matched by Sale.legacy_id)
is skipped. Each order is imported in its own savepoint, so one bad
order does not affect the rest. Pass --dry-run to see what would
happen without committing anything.
"""
import json
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from customer_api.models import CustomerProfile
from product_api.models import Product
from product_api.services.product import get_or_create_default_variant
from sale_api.models import (
    PaymentMethod, PaymentStatus, Sale, SaleItem, SaleStatus,
)
from user_api.credentials import phone_candidates
from user_api.models import User
from user_api.phone import clean_user_phone

STATUS_MAP = {
    "wc-completed": SaleStatus.DELIVERED,
    "wc-processing": SaleStatus.PROCESSING,
    "wc-cancelled": SaleStatus.CANCELLED,
    "trash": SaleStatus.CANCELLED,
}

PAYMENT_METHOD_CODE_MAP = {
    "cod": "COD",
    "sslcommerz": "SSLCOMMERZ",
}


def _parse_datetime(value):
    if not value:
        return None
    parsed = parse_datetime(value)
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, dt_timezone.utc)
    return parsed


class Command(BaseCommand):
    help = "Import historical orders from resources/orders.json"

    def add_arguments(self, parser):
        parser.add_argument("json_file", type=str)
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Run the full import, then roll back. Nothing is saved.",
        )

    def handle(self, *args, **options):
        json_file = options["json_file"]
        dry_run = options["dry_run"]

        with open(json_file, "r", encoding="utf-8") as fp:
            orders = json.load(fp)

        self.stdout.write(self.style.NOTICE(f"Loaded {len(orders)} orders"))

        self.counts = {
            "created": 0,
            "skipped_existing": 0,
            "users_created": 0,
            "profiles_created": 0,
            "phones_set": 0,
            "phones_skipped": 0,
            "failed": 0,
        }
        self.failures = []

        with transaction.atomic():
            for order in orders:
                # Counts a savepoint rolls back (e.g. a user created for
                # an order that later fails) must never reach self.counts:
                # only merge them in once the whole order has succeeded.
                order_counts = {
                    "users_created": 0,
                    "profiles_created": 0,
                    "phones_set": 0,
                    "phones_skipped": 0,
                }
                try:
                    with transaction.atomic():
                        skipped = self._import_one(order, order_counts)
                except Exception as exc:
                    self.counts["failed"] += 1
                    self.failures.append((order.get("legacy_id"), str(exc)))
                else:
                    if skipped:
                        self.counts["skipped_existing"] += 1
                    else:
                        self.counts["created"] += 1
                        for key, value in order_counts.items():
                            self.counts[key] += value

            if dry_run:
                transaction.set_rollback(True)

        self._print_summary(dry_run)

    def _import_one(self, order, order_counts):
        """Import one order. Returns True if it was already imported
        (skipped), False if it was just created."""
        legacy_id = order["legacy_id"]

        if Sale.objects.filter(legacy_id=legacy_id).exists():
            return True

        status = STATUS_MAP.get(order["status"])
        if status is None:
            raise CommandError(f"Unknown legacy status {order['status']!r}")

        created_at = _parse_datetime(order["date_created_gmt"])
        if created_at is None:
            raise CommandError(
                f"Order {legacy_id}: unparseable date_created_gmt"
            )

        customer = self._resolve_customer(order, created_at, order_counts)

        payment_method = None
        pm_code = PAYMENT_METHOD_CODE_MAP.get(order["payment_method"])
        if pm_code:
            payment_method = PaymentMethod.objects.filter(code=pm_code).first()

        total_amount = Decimal(str(order["total_amount"]))
        shipping_amount = Decimal(str(order["shipping_amount"]))
        tax_amount = Decimal(str(order["tax_amount"]))
        discount_amount = Decimal(str(order["discount_amount"]))
        subtotal_amount = (
            total_amount - tax_amount - shipping_amount + discount_amount
        )

        sale_items = []
        for raw_item in order["items"]:
            try:
                product = Product.objects.get(legacy_id=raw_item["product_id"])
            except Product.DoesNotExist:
                raise CommandError(
                    f"Order {legacy_id}: no Product with "
                    f"legacy_id={raw_item['product_id']} "
                    "(run import_products first)"
                )
            variant = get_or_create_default_variant(product=product)
            sale_items.append(SaleItem(
                product_variant=variant,
                quantity=raw_item["quantity"],
                unit_price=Decimal(str(raw_item["unit_price"])),
                line_total=Decimal(str(raw_item["line_total"])),
            ))

        sale = Sale.objects.create(
            customer=customer,
            payment_method=payment_method,
            sale_date=created_at.date(),
            invoice_number=f"WOO-{legacy_id}",
            legacy_id=legacy_id,
            channel=Sale.SaleChannel.WEBSITE,
            status=status,
            subtotal_amount=subtotal_amount,
            discount_amount=discount_amount,
            tax_amount=tax_amount,
            total_amount=total_amount,
            shipping_amount=shipping_amount,
            payment_status=(
                PaymentStatus.COLLECTED
                if order.get("date_paid_gmt") else PaymentStatus.UNPAID
            ),
            shipping_address_snapshot=order["shipping_address"] or {},
            billing_address_snapshot=order["billing_address"] or {},
        )
        # created_at/updated_at are auto_now_add/auto_now: backdate
        # them to the legacy order date after the fact.
        Sale.objects.filter(pk=sale.pk).update(
            created_at=created_at, updated_at=created_at,
        )

        for item in sale_items:
            item.sale = sale
        SaleItem.objects.bulk_create(sale_items)

        return False

    def _resolve_customer(self, order, order_created_at, order_counts):
        legacy_customer_id = order["customer_id"]
        email = order["billing_email"]

        user = None
        if legacy_customer_id:
            user = User.objects.filter(legacy_id=legacy_customer_id).first()
            if user is None:
                raise CommandError(
                    f"No User with legacy_id={legacy_customer_id} "
                    "(run import_users first)"
                )

        if user is None:
            user = User.objects.filter(email__iexact=email).first()

        created_user = False
        if user is None:
            billing = order["billing_address"] or {}
            user = User.objects.create_user(
                email=email,
                username=email,
                password=None,
                first_name=billing.get("first_name") or "",
                last_name=billing.get("last_name") or "",
                role="CUSTOMER",
                is_active=True,
                date_joined=order_created_at,
            )
            created_user = True
            order_counts["users_created"] += 1
            # added_at is auto_now_add: backdate it to match date_joined.
            User.objects.filter(pk=user.pk).update(added_at=order_created_at)

        profile, profile_created = CustomerProfile.objects.get_or_create(
            user=user,
            defaults={"customer_type": "WEBSITE"},
        )
        if profile_created:
            order_counts["profiles_created"] += 1
            if not created_user:
                # An existing (e.g. staff) user ordering for the first
                # time: created_at should still reflect this order,
                # not today, for anyone whose only activity is here.
                CustomerProfile.objects.filter(pk=profile.pk).update(
                    created_at=order_created_at,
                )

        if created_user or not user.phone:
            self._assign_phone(
                user,
                (order["billing_address"] or {}).get("phone"),
                order_counts,
            )

        return profile

    def _assign_phone(self, user, raw_phone, order_counts):
        if not raw_phone:
            return
        for candidate in phone_candidates(raw_phone):
            try:
                cleaned = clean_user_phone(candidate, exclude_pk=user.pk)
            except serializers.ValidationError:
                continue
            if cleaned:
                user.phone = cleaned
                user.save(update_fields=["phone"])
                order_counts["phones_set"] += 1
                return
        order_counts["phones_skipped"] += 1

    def _print_summary(self, dry_run):
        if dry_run:
            self.stdout.write(self.style.WARNING(
                "DRY RUN: nothing was committed."
            ))
        self.stdout.write(self.style.SUCCESS(
            f"Created: {self.counts['created']}"
        ))
        self.stdout.write(
            f"Already imported (skipped): {self.counts['skipped_existing']}"
        )
        self.stdout.write(f"New users created: {self.counts['users_created']}")
        self.stdout.write(
            f"New customer profiles created: {self.counts['profiles_created']}"
        )
        self.stdout.write(f"Phones set: {self.counts['phones_set']}")
        self.stdout.write(
            f"Phones skipped (unparseable or taken): "
            f"{self.counts['phones_skipped']}"
        )
        if self.failures:
            self.stdout.write(self.style.ERROR(
                f"Failed: {self.counts['failed']}"
            ))
            for legacy_id, reason in self.failures:
                self.stdout.write(self.style.ERROR(
                    f"  order {legacy_id}: {reason}"
                ))
