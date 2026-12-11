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
    net_ltv = serializers.DecimalField(max_digits=15, decimal_places=2)
    average_order_value = serializers.DecimalField(
        max_digits=15, decimal_places=2, allow_null=True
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
