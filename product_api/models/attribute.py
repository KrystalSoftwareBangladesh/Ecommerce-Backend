# product_api/models/attribute.py
import re
from decimal import Decimal, InvalidOperation

from django.db import models
from django.db.models.functions import Lower
from django.utils.text import slugify

from EcommerceBackend.core.models import (
    TimeStampedModel, UserStampedModel, SoftDeleteModel
)


_SEPARATORS = re.compile(r"[\s\-_]+")
_LEADING_NUMBER = re.compile(r"^\s*(\d+(?:\.\d+)?)")


def normalize_attribute_value(value):
    """
    Matching key for an attribute value: case-insensitive and blind to
    spaces, hyphens and underscores, so "16GB", "16 gb" and "16-GB" are
    one value. Other punctuation is kept ("1.5TB" is not "15TB").
    """
    return _SEPARATORS.sub("", (value or "").strip().casefold())


def parse_numeric_value(value):
    """Leading number of a value ("3200MHz" -> 3200), else None."""
    match = _LEADING_NUMBER.match(value or "")
    if not match:
        return None
    try:
        return Decimal(match.group(1))
    except InvalidOperation:
        return None


def _unique_slug(model, base, **scope):
    base_slug = slugify(base) or "item"
    slug = base_slug
    counter = 1
    qs = model.objects.filter(deleted_at__isnull=True, **scope)
    while qs.filter(slug=slug).exists():
        slug = f"{base_slug}-{counter}"
        counter += 1
    return slug


class Attribute(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A product property such as "RAM Type" or "Capacity". Its values are
    shared by every product that has them, so filters stay consistent.
    """
    name = models.CharField(max_length=100)
    slug = models.SlugField(
        max_length=120,
        help_text="Generated from the name on create and never changed, "
                  "so filter URLs stay stable.",
    )
    group = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text='Specification section, e.g. "Memory" or "Display".',
    )
    unit = models.CharField(max_length=30, blank=True, default="")
    is_filterable = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Offer this attribute as a storefront filter.",
    )
    display_order = models.PositiveIntegerField(default=1, db_index=True)

    class Meta:
        ordering = ["display_order", "name", "id"]
        verbose_name = "Attribute"
        verbose_name_plural = "Attributes"
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_attribute_name",
            ),
            models.UniqueConstraint(
                fields=["slug"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_attribute_slug",
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.pk and not self.slug:
            self.slug = _unique_slug(Attribute, self.name)
        super().save(*args, **kwargs)


class AttributeValue(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """One value of an attribute, e.g. "DDR5" for "RAM Type"."""
    attribute = models.ForeignKey(
        Attribute,
        on_delete=models.CASCADE,
        related_name="values",
    )
    value = models.CharField(max_length=255)
    slug = models.SlugField(
        max_length=255,
        help_text="Generated from the value on create and never changed.",
    )
    normalized_value = models.CharField(
        max_length=255,
        editable=False,
        help_text="Duplicate-detection key; see normalize_attribute_value.",
    )
    numeric_value = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
        editable=False,
        help_text="Leading number of the value, used for natural sorting.",
    )
    display_order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = [
            "attribute", "display_order", "numeric_value", "value", "id",
        ]
        verbose_name = "Attribute Value"
        verbose_name_plural = "Attribute Values"
        constraints = [
            models.UniqueConstraint(
                fields=["attribute", "normalized_value"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_attribute_value",
            ),
            models.UniqueConstraint(
                fields=["attribute", "slug"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_attribute_value_slug",
            ),
        ]

    def __str__(self):
        return f"{self.attribute.name}: {self.value}"

    def save(self, *args, **kwargs):
        self.value = (self.value or "").strip()
        self.normalized_value = normalize_attribute_value(self.value)
        self.numeric_value = parse_numeric_value(self.value)
        if not self.pk and not self.slug:
            self.slug = _unique_slug(
                AttributeValue, self.value, attribute=self.attribute,
            )
        super().save(*args, **kwargs)


class ProductAttributeValue(TimeStampedModel):
    """Tags a product with one attribute value."""
    product = models.ForeignKey(
        "product_api.Product",
        on_delete=models.CASCADE,
        related_name="attribute_values",
    )
    value = models.ForeignKey(
        AttributeValue,
        on_delete=models.CASCADE,
        related_name="product_links",
    )

    class Meta:
        ordering = ["product", "value"]
        verbose_name = "Product Attribute Value"
        verbose_name_plural = "Product Attribute Values"
        constraints = [
            models.UniqueConstraint(
                fields=["product", "value"],
                name="unique_product_attribute_value",
            ),
        ]
        indexes = [
            models.Index(
                fields=["value", "product"],
                name="product_attr_value_product_idx",
            ),
        ]

    def __str__(self):
        return f"{self.product} - {self.value}"
