# customer_api/filters.py
import django_filters

from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, NullIf, Replace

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

    phone_valid = django_filters.BooleanFilter(
        method="filter_phone_valid",
        help_text=(
            "true: the customer's phone is a valid number; false: the "
            "customer has a phone that is not valid. A customer with no "
            "phone is in neither."),
    )

    class Meta:
        model = CustomerProfile
        fields = [
            "customer_type", "is_active", "sms_marketing_opt_out",
            "duplicate_phone", "duplicate_email", "has_phone", "has_email",
            "phone_valid",
        ]

    def filter_has_phone(self, queryset, name, value):
        if value is None:
            return queryset
        # User.phone is stored as NULL when blank; "" is covered too.
        no_phone = Q(user__phone__isnull=True) | Q(user__phone="")
        return queryset.exclude(no_phone) if value else queryset.filter(
            no_phone)

    def filter_phone_valid(self, queryset, name, value):
        if value is None:
            return queryset
        # The phone the list shows, with the separators the shared rule
        # ignores (EcommerceBackend.core.phone) removed. Replace() and
        # __regex run on every database, unlike REGEXP_REPLACE.
        phone = Coalesce(
            NullIf("user__phone", Value("")),
            NullIf("phone", Value("")),
        )
        for separator in (" ", "\t", "\n", "\r", "-", "(", ")", "."):
            phone = Replace(phone, Value(separator), Value(""))
        queryset = queryset.annotate(
            shown_phone=Coalesce(
                NullIf("user__phone", Value("")),
                NullIf("phone", Value("")),
            ),
            cleaned_phone=phone,
        ).exclude(shown_phone__isnull=True)
        # [0-9], not \d: the same digits on every database.
        valid = Q(cleaned_phone__regex=r"^\+?[0-9]{7,15}$")
        return queryset.filter(valid) if value else queryset.exclude(valid)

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
