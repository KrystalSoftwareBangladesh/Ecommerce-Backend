# product_api/services/attribute.py
from django.db import transaction
from django.db.models import Count, Exists, OuterRef

from rest_framework.exceptions import ValidationError

from product_api.models import AttributeValue, ProductAttributeValue
from product_api.models.attribute import normalize_attribute_value


ATTRIBUTE_QUERY_PREFIX = "attr_"


def _active_links():
    return ProductAttributeValue.objects.filter(
        value__deleted_at__isnull=True,
        value__attribute__deleted_at__isnull=True,
    )


@transaction.atomic
def get_or_create_attribute_value(*, attribute, value, user=None):
    """
    Return the attribute's active value matching ``value`` (by its
    normalized key) or create it. Returns ``(attribute_value, created)``.
    """
    value = (value or "").strip()
    if not value:
        raise ValidationError({"value": "This field may not be blank."})

    existing = AttributeValue.objects.filter(
        attribute=attribute,
        normalized_value=normalize_attribute_value(value),
        deleted_at__isnull=True,
    ).first()
    if existing is not None:
        return existing, False

    created = AttributeValue.objects.create(
        attribute=attribute,
        value=value,
        created_by=user,
        updated_by=user,
    )
    return created, True


def _used_by_active_products(links):
    return links.filter(product__is_active=True).count()


@transaction.atomic
def delete_attribute_value(*, attribute_value, user=None):
    """
    Soft-delete a value. Blocked while an active product uses it, so a
    delete never silently strips data from live products; links held only
    by inactive products are removed.
    """
    links = ProductAttributeValue.objects.filter(value=attribute_value)
    in_use = _used_by_active_products(links)
    if in_use:
        raise ValidationError({
            "detail": (
                f"This value is used by {in_use} active product(s). "
                "Remove it from those products first."
            )
        })
    links.delete()
    if user is not None:
        attribute_value.updated_by = user
        attribute_value.save(update_fields=["updated_by", "updated_at"])
    attribute_value.soft_delete()


@transaction.atomic
def delete_attribute(*, attribute, user=None):
    """
    Soft-delete an attribute and its values. Blocked while any of its
    values is used by an active product.
    """
    links = ProductAttributeValue.objects.filter(value__attribute=attribute)
    in_use = _used_by_active_products(links)
    if in_use:
        raise ValidationError({
            "detail": (
                f"This attribute is used by {in_use} active product "
                "value(s). Remove it from those products first."
            )
        })
    links.delete()
    for attribute_value in attribute.values.filter(deleted_at__isnull=True):
        attribute_value.soft_delete()
    if user is not None:
        attribute.updated_by = user
        attribute.save(update_fields=["updated_by", "updated_at"])
    attribute.soft_delete()


@transaction.atomic
def set_product_attribute_values(*, product, attribute_values):
    """Replace the product's attribute values with ``attribute_values``."""
    wanted = {value.pk for value in attribute_values}
    current = set(
        ProductAttributeValue.objects.filter(product=product)
        .values_list("value_id", flat=True)
    )
    ProductAttributeValue.objects.filter(
        product=product, value_id__in=current - wanted,
    ).delete()
    ProductAttributeValue.objects.bulk_create([
        ProductAttributeValue(product=product, value_id=value_id)
        for value_id in wanted - current
    ])


def parse_attribute_selections(query_params):
    """
    Read ``attr_<attribute-slug>=<value-slug>,<value-slug>`` parameters
    into ``{attribute_slug: [value_slug, ...]}``. Repeated parameters are
    merged; empty values are ignored.
    """
    selections = {}
    for key in query_params.keys():
        if not key.startswith(ATTRIBUTE_QUERY_PREFIX):
            continue
        attribute_slug = key[len(ATTRIBUTE_QUERY_PREFIX):].strip()
        if not attribute_slug:
            continue
        slugs = []
        for raw in query_params.getlist(key):
            for part in raw.split(","):
                part = part.strip()
                if part and part not in slugs:
                    slugs.append(part)
        if slugs:
            selections.setdefault(attribute_slug, [])
            for slug in slugs:
                if slug not in selections[attribute_slug]:
                    selections[attribute_slug].append(slug)
    return selections


def filter_products_by_attributes(queryset, selections):
    """
    Keep products that have, for every selected attribute, at least one
    of its selected values (OR within an attribute, AND across them).
    """
    for attribute_slug, value_slugs in selections.items():
        queryset = queryset.filter(Exists(
            _active_links().filter(
                product=OuterRef("pk"),
                value__attribute__slug=attribute_slug,
                value__slug__in=value_slugs,
            )
        ))
    return queryset


def _count_values(product_queryset, *, only_attribute=None,
                  exclude_attributes=()):
    links = _active_links().filter(
        value__attribute__is_filterable=True,
        product__in=product_queryset.values("pk"),
    )
    if only_attribute is not None:
        links = links.filter(value__attribute__slug=only_attribute)
    if exclude_attributes:
        links = links.exclude(value__attribute__slug__in=exclude_attributes)
    rows = (
        links.values("value_id")
        .annotate(count=Count("product_id", distinct=True))
    )
    return {row["value_id"]: row["count"] for row in rows}


def get_attribute_facets(*, product_queryset, selections):
    """
    Filterable attributes and their values, with the number of products
    in ``product_queryset`` that each value would match.

    Counts are disjunctive: an attribute's own selection is ignored when
    counting that attribute, so its other values still show what picking
    them would add, while every other attribute narrows the count.
    """
    # Attributes without a selection: narrowed by every selection.
    counts = _count_values(
        filter_products_by_attributes(product_queryset, selections),
        exclude_attributes=list(selections),
    )
    # Each selected attribute: narrowed by every *other* selection.
    for attribute_slug in selections:
        others = {
            slug: values for slug, values in selections.items()
            if slug != attribute_slug
        }
        counts.update(_count_values(
            filter_products_by_attributes(product_queryset, others),
            only_attribute=attribute_slug,
        ))

    selected_ids = set()
    for attribute_slug, value_slugs in selections.items():
        selected_ids.update(
            AttributeValue.objects.filter(
                attribute__slug=attribute_slug,
                attribute__deleted_at__isnull=True,
                attribute__is_filterable=True,
                slug__in=value_slugs,
                deleted_at__isnull=True,
            ).values_list("id", flat=True)
        )

    values = (
        AttributeValue.objects.filter(
            id__in=set(counts) | selected_ids,
            deleted_at__isnull=True,
        )
        .select_related("attribute")
        .order_by(
            "attribute__display_order", "attribute__name", "attribute_id",
            "display_order", "numeric_value", "value", "id",
        )
    )

    facets = []
    by_attribute = {}
    for attribute_value in values:
        attribute = attribute_value.attribute
        facet = by_attribute.get(attribute.pk)
        if facet is None:
            facet = {
                "id": attribute.pk,
                "name": attribute.name,
                "slug": attribute.slug,
                "group": attribute.group,
                "unit": attribute.unit,
                "values": [],
            }
            by_attribute[attribute.pk] = facet
            facets.append(facet)
        facet["values"].append({
            "id": attribute_value.pk,
            "value": attribute_value.value,
            "slug": attribute_value.slug,
            "count": counts.get(attribute_value.pk, 0),
            "selected": attribute_value.pk in selected_ids,
        })
    return facets


def get_product_attributes(product):
    """
    The product's active attribute values grouped per attribute, in
    display order, for the product detail response.
    """
    links = (
        _active_links()
        .filter(product=product)
        .select_related("value__attribute")
        .order_by(
            "value__attribute__display_order", "value__attribute__name",
            "value__attribute_id", "value__display_order",
            "value__numeric_value", "value__value", "value_id",
        )
    )
    grouped = []
    by_attribute = {}
    for link in links:
        attribute = link.value.attribute
        entry = by_attribute.get(attribute.pk)
        if entry is None:
            entry = {
                "id": attribute.pk,
                "name": attribute.name,
                "slug": attribute.slug,
                "group": attribute.group,
                "unit": attribute.unit,
                "is_filterable": attribute.is_filterable,
                "values": [],
            }
            by_attribute[attribute.pk] = entry
            grouped.append(entry)
        entry["values"].append({
            "id": link.value.pk,
            "value": link.value.value,
            "slug": link.value.slug,
        })
    return grouped


__all__ = [
    "ATTRIBUTE_QUERY_PREFIX",
    "get_or_create_attribute_value",
    "delete_attribute_value",
    "delete_attribute",
    "set_product_attribute_values",
    "parse_attribute_selections",
    "filter_products_by_attributes",
    "get_attribute_facets",
    "get_product_attributes",
]
