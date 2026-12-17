# email_api/filters.py
import django_filters

from rest_framework.exceptions import ValidationError

from email_api.constants import EmailStatus
from email_api.models.email_log import EmailLog


class NumberInFilter(
    django_filters.BaseInFilter, django_filters.NumberFilter
):
    """Comma-separated numbers, e.g. ``3,4``."""


class EmailLogFilter(django_filters.FilterSet):
    status = NumberInFilter(
        field_name="status",
        lookup_expr="in",
        help_text=(
            "One or several comma-separated statuses: "
            "1 Pending, 2 Processing, 3 Sent, 4 Failed (e.g. `3,4`)."
        ),
    )

    class Meta:
        model = EmailLog
        fields = ["status", "email_type", "provider", "campaign"]

    def filter_queryset(self, queryset):
        statuses = self.form.cleaned_data.get("status")
        valid = {int(choice) for choice in EmailStatus.values}
        if statuses and not {int(s) for s in statuses} <= valid:
            raise ValidationError({"status": "Unknown email status."})
        return super().filter_queryset(queryset)
