# product_api/filters.py
import django_filters
from django.db.models import Exists, OuterRef
from rest_framework import filters

from product_api.models import Brand, Product
from product_api.services import (
    filter_products_by_attributes,
    parse_attribute_selections,
)


class ProductAttributeFilterBackend(filters.BaseFilterBackend):
    """
    Filter products by attribute values given as
    ``attr_<attribute-slug>=<value-slug>,<value-slug>``: OR within one
    attribute, AND across attributes.
    """

    def filter_queryset(self, request, queryset, view):
        selections = parse_attribute_selections(request.query_params)
        if not selections:
            return queryset
        return filter_products_by_attributes(queryset, selections)


class BrandFilter(django_filters.FilterSet):
    """Brand list filters: `is_active` and `no_product` (issue #981).

    `no_product` is an `Exists` subquery, like `no_product` on
    categories, so it adds no join and cannot duplicate or drop rows.
    It counts the same products as the list's `product_count`: active,
    not deleted.
    """

    no_product = django_filters.BooleanFilter(
        method='filter_no_product',
        help_text=(
            'If true, only brands with no active product; '
            'if false, only brands with at least one.'
        ),
    )

    class Meta:
        model = Brand
        fields = ['is_active']

    def filter_no_product(self, queryset, name, value):
        has_product = Exists(
            Product.objects.filter(
                brand=OuterRef('pk'),
                is_active=True,
                deleted_at__isnull=True,
            )
        )
        if value is True:
            return queryset.filter(~has_product)
        if value is False:
            return queryset.filter(has_product)
        return queryset
