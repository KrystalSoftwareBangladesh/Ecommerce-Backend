# user_api/filters.py
import django_filters

from django.db.models import Count, Q
from django.db.models.functions import Lower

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

    class Meta:
        model = User
        fields = ['role', 'duplicate_email']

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
