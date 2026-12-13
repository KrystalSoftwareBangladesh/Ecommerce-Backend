# user_api/filters.py
import django_filters

from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, NullIf

from user_api.models import User


class UserFilter(django_filters.FilterSet):
    """
    Filters for the user list.
    """
    role = django_filters.NumberFilter(
        field_name='groups__id',
        help_text='Identifier of the role (Group) the user is assigned to',
    )
    duplicate_email = django_filters.BooleanFilter(
        method="filter_duplicate_email",
    )
    duplicate_phone = django_filters.BooleanFilter(
        method="filter_duplicate_phone",
        help_text=(
            'Accounts that share a phone number (User.phone, else the '
            'customer profile phone)'
        ),
    )

    class Meta:
        model = User
        fields = ['role', 'duplicate_email', 'duplicate_phone']

    def filter_duplicate_phone(self, queryset, name, value):
        if value is None:
            return queryset

        # User.phone is unique, so it alone can never be duplicated. Use the
        # phone staff see, as the customers list does: User.phone, else the
        # customer profile's own phone (not unique). A number held in either
        # field counts, over every account.
        effective = Coalesce(
            NullIf("phone", Value("")),
            NullIf("customer_profile__phone", Value("")),
        )
        duplicate_phones = (
            User.objects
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
        # false branch too (`NULL IN (...)` is neither true nor false).
        return queryset.filter(
            Q(effective_phone__isnull=True)
            | ~Q(effective_phone__in=duplicate_phones)
        )

    def filter_duplicate_email(self, queryset, name, value):
        if value is None:
            return queryset

        duplicate_emails = (
            User.objects
            .exclude(email__isnull=True)
            .exclude(email__exact="")
            .annotate(email_lower=Lower("email"))
            .values("email_lower")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("email_lower", flat=True)
        )

        queryset = queryset.annotate(email_lower=Lower("email"))
        if value:
            return queryset.filter(email_lower__in=duplicate_emails)

        # A blank/null email is never "a duplicate", so it belongs in the
        # false branch too. `email_lower__in=...` alone would silently drop
        # it: SQL's `NULL IN (...)` is neither true nor false, so a plain
        # `.exclude()` would match nothing for those rows.
        return queryset.filter(
            Q(email__isnull=True) | ~Q(email_lower__in=duplicate_emails)
        )
