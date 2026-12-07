# product_api/filters.py
from rest_framework import filters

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
