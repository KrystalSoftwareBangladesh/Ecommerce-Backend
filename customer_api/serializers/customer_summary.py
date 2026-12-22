# customer_api/serializers/customer_summary.py
from rest_framework import serializers


class CustomerSummaryLastOrderSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    invoice_number = serializers.CharField(allow_null=True)
    sale_date = serializers.DateField()
    status = serializers.CharField()


class CustomerSummarySerializer(serializers.Serializer):
    """Response of `GET /api/v1/customers/{id}/summary/` (read-only)."""

    customer_id = serializers.IntegerField()
    # An order total holds 13 integer digits; the sum over many orders
    # needs more room, or quantizing fails and the endpoint answers 500.
    net_ltv = serializers.DecimalField(max_digits=22, decimal_places=2)
    average_order_value = serializers.DecimalField(
        max_digits=22, decimal_places=2, allow_null=True
    )
    total_orders = serializers.IntegerField()
    cancelled_orders = serializers.IntegerField()
    delivered_orders = serializers.IntegerField()
    returned_orders = serializers.IntegerField()
    return_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=1,
        allow_null=True,
        help_text="Returned out of delivered + returned orders, in %.",
    )
    last_order = CustomerSummaryLastOrderSerializer(allow_null=True)


class CustomerVerificationSerializer(serializers.Serializer):
    """Response of `GET /api/v1/customers/{id}/verification/`."""

    customer_id = serializers.IntegerField()
    email_verified = serializers.BooleanField()
    phone_verified = serializers.BooleanField()


class CustomerOverviewSerializer(serializers.Serializer):
    """Response of `GET /api/v1/customers/reports/overview/` (read-only)."""

    total_customers = serializers.IntegerField()
    new_last_7_days = serializers.IntegerField()
    new_last_30_days = serializers.IntegerField()
    total_orders = serializers.IntegerField(
        help_text="Orders that are not cancelled or returned, across "
                  "the active customers in scope.")
    ordering_customers = serializers.IntegerField(
        help_text="Customers with at least one order that is not "
                  "cancelled or returned.")
    conversion_rate = serializers.DecimalField(
        max_digits=5, decimal_places=1, allow_null=True,
        help_text="Ordering customers out of all customers, in %.")
    repeat_customers = serializers.IntegerField(
        help_text="Customers with two or more such orders.")
    repeat_rate = serializers.DecimalField(
        max_digits=5, decimal_places=1, allow_null=True,
        help_text="Repeat customers out of ordering customers, in %.")
    valid_phone_customers = serializers.IntegerField()
    valid_phone_rate = serializers.DecimalField(
        max_digits=5, decimal_places=1, allow_null=True)
    valid_email_customers = serializers.IntegerField()
    valid_email_rate = serializers.DecimalField(
        max_digits=5, decimal_places=1, allow_null=True)
    reachable_customers = serializers.IntegerField(
        help_text="Customers with a valid phone or a valid email.")
    reachable_rate = serializers.DecimalField(
        max_digits=5, decimal_places=1, allow_null=True)
