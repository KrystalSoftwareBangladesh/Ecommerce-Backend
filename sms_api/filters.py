# sms_api/filters.py
import django_filters

from rest_framework.exceptions import ValidationError

from sms_api.constants import SmsStatus
from sms_api.models import SmsLog


class NumberInFilter(
    django_filters.BaseInFilter, django_filters.NumberFilter
):
    """Comma-separated numbers, e.g. ``3,4``."""


class SmsLogFilter(django_filters.FilterSet):
    status = NumberInFilter(
        field_name="status",
        lookup_expr="in",
        help_text=(
            "One or several comma-separated statuses: "
            "1 Pending, 2 Processing, 3 Sent, 4 Failed (e.g. `3,4`)."
        ),
    )

    class Meta:
        model = SmsLog
        fields = ["status", "sms_type", "provider", "campaign"]

    def filter_queryset(self, queryset):
        statuses = self.form.cleaned_data.get("status")
        valid = {int(choice) for choice in SmsStatus.values}
        if statuses and not {int(s) for s in statuses} <= valid:
            raise ValidationError({"status": "Unknown SMS status."})
        return super().filter_queryset(queryset)
