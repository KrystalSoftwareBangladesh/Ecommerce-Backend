# customer_api/filters.py
import django_filters

from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, NullIf

from customer_api.models import CustomerProfile


class CustomerFilter(django_filters.FilterSet):
    duplicate_phone = django_filters.BooleanFilter(
        method="filter_duplicate_phone",
    )
    duplicate_email = django_filters.BooleanFilter(
        method="filter_duplicate_email",
    )
    has_phone = django_filters.BooleanFilter(
        method="filter_has_phone",
        help_text=(
            "true: the customer's user account has a phone; false: it has "
            "none. Reads User.phone only, never CustomerProfile.phone."),
    )
    has_email = django_filters.BooleanFilter(
        method="filter_has_email",
        help_text=(
            "true: the customer's user account has an email; false: it has "
            "none. Reads User.email."),
    )

    class Meta:
        model = CustomerProfile
        fields = [
            "customer_type", "is_active", "sms_marketing_opt_out",
            "duplicate_phone", "duplicate_email", "has_phone", "has_email",
        ]

    def filter_has_phone(self, queryset, name, value):
        if value is None:
            return queryset
        # User.phone is stored as NULL when blank; "" is covered too.
        no_phone = Q(user__phone__isnull=True) | Q(user__phone="")
        return queryset.exclude(no_phone) if value else queryset.filter(
            no_phone)

    def filter_has_email(self, queryset, name, value):
        if value is None:
            return queryset
        # User.email may be NULL or an empty string when not set.
        no_email = Q(user__email__isnull=True) | Q(user__email="")
        return queryset.exclude(no_email) if value else queryset.filter(
            no_email)

    def filter_duplicate_phone(self, queryset, name, value):
        if value is None:
            return queryset

        # The phone staff see: User.phone, else the profile's own phone
        # (CustomerProfile.account_phone). Compared by that value, so a
        # number held in either field counts.
        effective = Coalesce(
            NullIf("user__phone", Value("")),
            NullIf("phone", Value("")),
        )
        duplicate_phones = (
            CustomerProfile.objects
            .annotate(effective_phone=effective)
            .exclude(effective_phone__isnull=True)
            .values("effective_phone")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("effective_phone", flat=True)
        )

        queryset = queryset.annotate(effective_phone=effective)
        if value:
            return queryset.filter(effective_phone__in=duplicate_phones)

        # A blank/null phone is never "a duplicate", so it belongs in the
        # false branch too. `effective_phone__in=...` alone would silently
        # drop it: SQL's `NULL IN (...)` is neither true nor false, so a
        # plain `.exclude()` would match nothing for those rows.
        return queryset.filter(
            Q(effective_phone__isnull=True)
            | ~Q(effective_phone__in=duplicate_phones)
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
