# customer_api/services/customer_overview.py
"""Overview figures for the admin customers page (issue #733)."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from EcommerceBackend.core.months import last_month_starts, monthly_trend
from customer_api.models import CustomerProfile
from customer_api.phone_query import (
    annotate_user_phone,
    valid_email_q,
    valid_phone_q,
)
from sale_api.models import Sale, SaleStatus

RATE_PLACES = Decimal("0.1")
# An order that counts as the customer having ordered: the same definition
# as the product-review rule, so a cancelled or returned order does not.
NOT_ORDERED = (SaleStatus.CANCELLED, SaleStatus.RETURNED)


def _rate(part, whole):
    """``part`` as a percentage of ``whole`` (1 decimal), None if no whole."""
    if not whole:
        return None
    return (Decimal(part) * 100 / whole).quantize(RATE_PLACES)


def get_customer_overview(now=None):
    """
    Counts and rates over the active customer profiles, every channel:

    - total, and new in the last 7 and 30 days by registration time
      (``User.date_joined``);
    - total orders (qualifying orders across these customers);
    - ordering customers (at least one qualifying order) and the
      conversion rate (out of all customers);
    - repeat customers (two or more qualifying orders) and the repeat rate
      (out of the ordering customers);
    - customers with a valid phone (``User.phone``), a valid email, and
      either (reachable), each with its rate out of all customers.
    """
    now = now or timezone.now()
    customers = CustomerProfile.objects.filter(is_active=True)

    total = customers.count()
    new_7 = customers.filter(
        user__date_joined__gte=now - timedelta(days=7)).count()
    new_30 = customers.filter(
        user__date_joined__gte=now - timedelta(days=30)).count()

    qualifying_sales = (
        Sale.objects
        .filter(is_active=True, customer__in=customers)
        .exclude(status__in=NOT_ORDERED)
    )
    total_orders = qualifying_sales.count()
    per_customer = (
        qualifying_sales
        .order_by()
        .values("customer")
        .annotate(orders=Count("id"))
    )
    ordering = per_customer.count()
    repeat = per_customer.filter(orders__gte=2).count()

    annotated = annotate_user_phone(customers)
    phone = valid_phone_q()
    email = valid_email_q()
    valid_phone = annotated.filter(phone).count()
    valid_email = annotated.filter(email).count()
    reachable = annotated.filter(phone | email).count()

    return {
        "total_customers": total,
        "new_last_7_days": new_7,
        "new_last_30_days": new_30,
        "total_orders": total_orders,
        "ordering_customers": ordering,
        "conversion_rate": _rate(ordering, total),
        "repeat_customers": repeat,
        "repeat_rate": _rate(repeat, ordering),
        "valid_phone_customers": valid_phone,
        "valid_phone_rate": _rate(valid_phone, total),
        "valid_email_customers": valid_email,
        "valid_email_rate": _rate(valid_email, total),
        "reachable_customers": reachable,
        "reachable_rate": _rate(reachable, total),
    }


def get_signup_report(days, today=None):
    """
    New active customers per day over the last ``days`` days.

    A customer registers on ``User.date_joined``. The window ends today
    (``today`` defaults to the current date) and every day in it is
    present, with a count of 0 where nobody signed up.
    """
    end_date = today or timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    daily_rows = (
        CustomerProfile.objects.filter(
            is_active=True,
            user__date_joined__date__gte=start_date,
            user__date_joined__date__lte=end_date,
        )
        .annotate(day=TruncDate("user__date_joined"))
        .order_by()
        .values("day")
        .annotate(count=Count("id"))
    )
    daily_map = {row["day"]: row["count"] for row in daily_rows}

    daily_trend = []
    cursor = start_date
    while cursor <= end_date:
        daily_trend.append({
            "date": cursor,
            "count": daily_map.get(cursor, 0),
        })
        cursor += timedelta(days=1)

    return {
        "period": {
            "days": days,
            "start_date": start_date,
            "end_date": end_date,
        },
        "daily_trend": daily_trend,
    }


def get_monthly_signup_report(today=None):
    """
    New active customers per calendar month, last 12 months.

    A customer registers on ``User.date_joined``. The newest month is the
    current, unfinished one; months with no signups are present with 0.
    """
    today = today or timezone.now().date()
    months = last_month_starts(today)

    rows = (
        CustomerProfile.objects.filter(
            is_active=True,
            user__date_joined__date__gte=months[0],
            user__date_joined__date__lte=today,
        )
        .annotate(month=TruncMonth("user__date_joined"))
        .order_by()
        .values("month")
        .annotate(count=Count("id"))
    )
    counts = {
        (row["month"].year, row["month"].month): row["count"]
        for row in rows
    }
    return {
        "period": {
            "months": len(months),
            "start_date": months[0],
            "end_date": today,
        },
        "monthly_trend": monthly_trend(months, counts),
    }
