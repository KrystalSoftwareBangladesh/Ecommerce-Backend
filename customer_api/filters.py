# customer_api/filters.py
import django_filters

from django.db.models import Count, Exists, OuterRef, Q, Value
from django.db.models.functions import Lower, NullIf

from customer_api.models import CustomerAddress, CustomerProfile
from customer_api.phone_query import (
    annotate_user_phone,
    valid_email_q,
    valid_phone_q,
)
from customer_api.services.customer_overview import NOT_ORDERED
from customer_api.services.customer_verification import (
    email_verified_q,
    phone_verified_q,
)
from sale_api.models import Sale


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

    has_ordered = django_filters.BooleanFilter(
        method="filter_has_ordered",
        help_text=(
            "true: the customer has at least one order that is not "
            "cancelled or returned; false: none. The same orders the "
            "customers overview counts as ordering customers."),
    )
    has_shipping_address = django_filters.BooleanFilter(
        method="filter_has_shipping_address",
        help_text=(
            "true: the customer has at least one saved shipping address; "
            "false: none. Billing, inactive and deleted addresses do not "
            "count."),
    )
    repeat_customer = django_filters.BooleanFilter(
        method="filter_repeat_customer",
        help_text=(
            "true: active customers with two or more orders that are not "
            "cancelled or returned (the overview's repeat customers); "
            "false: the others."),
    )
    reachable = django_filters.BooleanFilter(
        method="filter_reachable",
        help_text=(
            "true: active customers with a valid User.phone or a valid "
            "email (the overview's reachable contacts); false: the "
            "others."),
    )
    phone_valid = django_filters.BooleanFilter(
        method="filter_phone_valid",
        help_text=(
            "true: the customer's phone is a valid number; false: the "
            "customer has a phone that is not valid. A customer with no "
            "phone is in neither."),
    )
    phone_verified = django_filters.BooleanFilter(
        method="filter_phone_verified",
        help_text=(
            "true: the account's current phone is verified; false: not "
            "verified (including no phone)."),
    )
    email_verified = django_filters.BooleanFilter(
        method="filter_email_verified",
        help_text=(
            "true: the account has an email and a verified email record; "
            "false: not verified (including no email)."),
    )

    class Meta:
        model = CustomerProfile
        fields = [
            "customer_type", "is_active", "sms_marketing_opt_out",
            "duplicate_phone", "duplicate_email", "has_phone", "has_email",
            "phone_valid", "has_ordered", "has_shipping_address",
            "repeat_customer", "reachable",
            "phone_verified", "email_verified",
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
        # The phone the list shows (User.phone) with the separators the
        # shared rule ignores removed (customer_api/phone_query.py).
        queryset = annotate_user_phone(queryset).exclude(
            shown_phone__isnull=True)
        valid = valid_phone_q()
        return queryset.filter(valid) if value else queryset.exclude(valid)

    def filter_has_ordered(self, queryset, name, value):
        if value is None:
            return queryset
        # An active order on any channel that is not cancelled or returned:
        # the definition behind the overview's ordering customers.
        ordered = Exists(
            Sale.objects
            .filter(customer=OuterRef("pk"), is_active=True)
            .exclude(status__in=NOT_ORDERED)
        )
        if value:
            # Active profiles only, like the overview's ordering customers.
            return queryset.filter(ordered, is_active=True)
        return queryset.exclude(ordered)

    def filter_repeat_customer(self, queryset, name, value):
        if value is None:
            return queryset
        repeat_ids = (
            Sale.objects
            .filter(is_active=True)
            .exclude(status__in=NOT_ORDERED)
            .order_by()
            .values("customer")
            .annotate(orders=Count("id"))
            .filter(orders__gte=2)
            .values("customer")
        )
        if value:
            return queryset.filter(pk__in=repeat_ids, is_active=True)
        return queryset.exclude(pk__in=repeat_ids)

    def filter_reachable(self, queryset, name, value):
        if value is None:
            return queryset
        reachable_ids = (
            annotate_user_phone(CustomerProfile.objects.all())
            .filter(valid_phone_q() | valid_email_q())
            .values("pk")
        )
        if value:
            return queryset.filter(pk__in=reachable_ids, is_active=True)
        return queryset.exclude(pk__in=reachable_ids)

    def filter_has_shipping_address(self, queryset, name, value):
        if value is None:
            return queryset
        has_address = Exists(
            CustomerAddress.objects.filter(
                customer=OuterRef("pk"),
                address_type=CustomerAddress.AddressType.SHIPPING,
                is_active=True, deleted_at__isnull=True,
            )
        )
        return queryset.filter(has_address) if value else queryset.exclude(
            has_address)

    def filter_phone_verified(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.filter(phone_verified_q()) if value else (
            queryset.exclude(phone_verified_q()))

    def filter_email_verified(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.filter(email_verified_q()) if value else (
            queryset.exclude(email_verified_q()))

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

        # The phone staff see: User.phone only (issue #726). It is unique
        # in the database, so no two customers can share it and `true`
        # matches nothing; the filter is kept so existing clients work.
        effective = NullIf("user__phone", Value(""))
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
