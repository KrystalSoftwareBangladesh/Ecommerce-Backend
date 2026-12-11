# customer_api/services/customer_summary.py
from decimal import Decimal

from django.db.models import Count, Q, Sum

from sale_api.models import Sale, SaleStatus


RATE_PLACES = Decimal("0.1")
MONEY_PLACES = Decimal("0.01")


def get_customer_summary(customer):
    """
    Order figures for one customer, from their active orders on every
    channel. Net LTV and the average count DELIVERED orders only; the
    return rate is RETURNED out of DELIVERED + RETURNED; the total and
    the last order count every status.
    """
    orders = Sale.objects.filter(customer=customer, is_active=True)

    totals = orders.aggregate(
        total_orders=Count("id"),
        cancelled_orders=Count(
            "id", filter=Q(status=SaleStatus.CANCELLED)
        ),
        delivered_orders=Count(
            "id", filter=Q(status=SaleStatus.DELIVERED)
        ),
        returned_orders=Count(
            "id", filter=Q(status=SaleStatus.RETURNED)
        ),
        net_ltv=Sum(
            "total_amount", filter=Q(status=SaleStatus.DELIVERED)
        ),
    )
    net_ltv = (totals["net_ltv"] or Decimal("0")).quantize(MONEY_PLACES)
    delivered = totals["delivered_orders"]
    returned = totals["returned_orders"]

    average_order_value = None
    if delivered:
        average_order_value = (net_ltv / delivered).quantize(MONEY_PLACES)

    return_rate = None
    if delivered + returned:
        return_rate = (
            Decimal(returned) * 100 / (delivered + returned)
        ).quantize(RATE_PLACES)

    last_order = (
        orders.order_by("-sale_date", "-created_at", "-id")
        .only("id", "invoice_number", "sale_date", "status")
        .first()
    )

    return {
        "customer_id": customer.id,
        "net_ltv": net_ltv,
        "average_order_value": average_order_value,
        "total_orders": totals["total_orders"],
        "cancelled_orders": totals["cancelled_orders"],
        "delivered_orders": delivered,
        "returned_orders": returned,
        "return_rate": return_rate,
        "last_order": last_order,
    }
