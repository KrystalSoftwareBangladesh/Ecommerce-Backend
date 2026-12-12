# customer_api/filters.py
import django_filters

from django.db.models import Count, Q
from django.db.models.functions import Lower

from customer_api.models import CustomerProfile


class CustomerFilter(django_filters.FilterSet):
    duplicate_phone = django_filters.BooleanFilter(
        method="filter_duplicate_phone",
    )
    duplicate_email = django_filters.BooleanFilter(
        method="filter_duplicate_email",
    )

    class Meta:
        model = CustomerProfile
        fields = [
            "customer_type", "is_active",
            "duplicate_phone", "duplicate_email",
        ]

    def filter_duplicate_phone(self, queryset, name, value):
        if value is None:
            return queryset

        duplicate_phones = (
            CustomerProfile.objects
            .exclude(phone__isnull=True)
            .exclude(phone__exact="")
            .values("phone")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("phone", flat=True)
        )

        if value:
            return queryset.filter(phone__in=duplicate_phones)

        # A blank/null phone is never "a duplicate", so it belongs in the
        # false branch too. `phone__in=...` alone would silently drop it:
        # SQL's `NULL IN (...)` is neither true nor false, so a plain
        # `.exclude()` would match nothing for those rows.
        return queryset.filter(
            Q(phone__isnull=True) | ~Q(phone__in=duplicate_phones)
        )

    def filter_duplicate_email(self, queryset, name, value):
        if value is None:
            return queryset

        duplicate_emails = (
            CustomerProfile.objects
            .exclude(user__email__isnull=True)
            .exclude(user__email__exact="")
            .annotate(email_lower=Lower("user__email"))
            .values("email_lower")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("email_lower", flat=True)
        )

        queryset = queryset.annotate(email_lower=Lower("user__email"))
        if value:
            return queryset.filter(email_lower__in=duplicate_emails)

        # Same null-safety as filter_duplicate_phone above.
        return queryset.filter(
            Q(user__email__isnull=True) | ~Q(email_lower__in=duplicate_emails)
        )
