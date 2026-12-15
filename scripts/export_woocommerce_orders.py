"""
Export historical orders from the legacy WooCommerce store (HPOS schema)
into resources/orders.json, for import_orders (issue #747).

Usage: python scripts/export_woocommerce_orders.py
"""
import json
from collections import defaultdict
from decimal import Decimal

import pymysql

DB_CONFIG = {
    "host": "localhost",
    "user": "bch_dev",
    "password": "Admin123#",
    "database": "bch_db",
    "charset": "utf8mb4",
    "cursorclass": pymysql.cursors.DictCursor,
}

OUTPUT_PATH = "resources/orders.json"

STATUS_WHITELIST = ("wc-completed", "wc-processing", "wc-cancelled", "trash")

ORDERS_SQL = """
    SELECT
        o.id AS legacy_id,
        o.status,
        o.total_amount,
        o.tax_amount,
        o.customer_id,
        o.billing_email,
        o.date_created_gmt,
        o.payment_method,
        od.date_paid_gmt,
        od.shipping_total_amount,
        od.discount_total_amount
    FROM wpoy_wc_orders o
    LEFT JOIN wpoy_wc_order_operational_data od ON od.order_id = o.id
    WHERE o.type = 'shop_order'
    ORDER BY o.date_created_gmt ASC
"""

ADDRESSES_SQL = """
    SELECT order_id, address_type, first_name, last_name, company,
           address_1, address_2, city, state, postcode, country,
           email, phone
    FROM wpoy_wc_order_addresses
"""

ITEMS_SQL = """
    SELECT order_id, product_id, variation_id, product_qty, product_net_revenue
    FROM wpoy_wc_order_product_lookup
"""


def clean_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def clean_address(row):
    if row is None:
        return None
    return {
        "first_name": row["first_name"] or "",
        "last_name": row["last_name"] or "",
        "company": row["company"] or "",
        "address_1": row["address_1"] or "",
        "address_2": row["address_2"] or "",
        "city": row["city"] or "",
        "state": row["state"] or "",
        "postcode": row["postcode"] or "",
        "country": row["country"] or "",
        "phone": row["phone"] or "",
    }


def main():
    connection = pymysql.connect(**DB_CONFIG)

    addresses_by_order = defaultdict(dict)
    items_by_order = defaultdict(list)

    with connection.cursor() as cursor:
        cursor.execute(ADDRESSES_SQL)
        for row in cursor.fetchall():
            addresses_by_order[row["order_id"]][row["address_type"]] = row

        cursor.execute(ITEMS_SQL)
        for row in cursor.fetchall():
            items_by_order[row["order_id"]].append(row)

        cursor.execute(ORDERS_SQL)
        orders = cursor.fetchall()

    exported = []
    skipped_status = defaultdict(int)
    reconciliation_mismatches = []

    for order in orders:
        if order["status"] not in STATUS_WHITELIST:
            skipped_status[order["status"]] += 1
            continue

        legacy_id = order["legacy_id"]
        order_addresses = addresses_by_order.get(legacy_id, {})
        billing = clean_address(order_addresses.get("billing"))
        shipping = clean_address(order_addresses.get("shipping"))

        items = [
            {
                "product_id": item["product_id"],
                "quantity": item["product_qty"],
                "unit_price": clean_value(
                    Decimal(str(item["product_net_revenue"]))
                    / item["product_qty"]
                    if item["product_qty"] else Decimal("0")
                ),
                "line_total": clean_value(
                    Decimal(str(item["product_net_revenue"]))
                ),
            }
            for item in items_by_order.get(legacy_id, [])
            if item["variation_id"] == 0
        ]

        shipping_amount = Decimal(str(order["shipping_total_amount"] or 0))
        total_amount = Decimal(str(order["total_amount"] or 0))
        line_total_sum = sum(
            (Decimal(i["line_total"]) for i in items), Decimal("0")
        )
        if line_total_sum + shipping_amount != total_amount:
            reconciliation_mismatches.append((
                legacy_id,
                str(line_total_sum),
                str(shipping_amount),
                str(total_amount),
            ))

        billing_email = (order["billing_email"] or "").strip().lower()
        exported.append({
            "legacy_id": legacy_id,
            "status": order["status"],
            "total_amount": clean_value(total_amount),
            "tax_amount": clean_value(Decimal(str(order["tax_amount"] or 0))),
            "shipping_amount": clean_value(shipping_amount),
            "discount_amount": clean_value(
                Decimal(str(order["discount_total_amount"] or 0))
            ),
            "customer_id": order["customer_id"] or 0,
            "billing_email": billing_email or None,
            "date_created_gmt": clean_value(order["date_created_gmt"]),
            "date_paid_gmt": clean_value(order["date_paid_gmt"]),
            "payment_method": order["payment_method"],
            "billing_address": billing,
            "shipping_address": shipping or billing,
            "items": items,
        })

    with open(OUTPUT_PATH, "w") as f:
        json.dump(exported, f, indent=2)

    print(f"Exported {len(exported)} orders to {OUTPUT_PATH}")
    if skipped_status:
        print("Skipped by status (not in whitelist):")
        for status, count in skipped_status.items():
            print(f"  {status}: {count}")
    if reconciliation_mismatches:
        print(
            f"\nWARNING: {len(reconciliation_mismatches)} order(s) where "
            "line totals + shipping != order total:"
        )
        for legacy_id, lines, shipping, total in (
            reconciliation_mismatches[:20]
        ):
            print(
                f"  order {legacy_id}: lines={lines} "
                f"shipping={shipping} total={total}"
            )
    else:
        print(
            "All orders reconcile: "
            "sum(line totals) + shipping == order total."
        )


if __name__ == "__main__":
    main()
