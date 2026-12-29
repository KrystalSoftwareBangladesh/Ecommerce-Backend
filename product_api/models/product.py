# product_api/models/product.py
from django.db import models
from django.contrib.auth import get_user_model
from django.utils.text import slugify

from EcommerceBackend.core.models import (
    TimeStampedModel, UserStampedModel, SoftDeleteModel
)
from category_api.models import Category

User = get_user_model()


class DiscountType(models.TextChoices):
    FLAT = 'FLAT', 'Flat amount'
    PERCENTAGE = 'PERCENTAGE', 'Percentage'


class Product(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    name = models.CharField(max_length=200)
    categories = models.ManyToManyField(
        Category,
        related_name='products',
        blank=True
    )
    current_selling_price = models.DecimalField(
        max_digits=12, decimal_places=2)
    legacy_id = models.BigIntegerField(
        unique=True,
        null=True,
        blank=True,
    )
    slug = models.SlugField(
        max_length=255,
        unique=True,
    )
    description = models.TextField(blank=True)
    short_description = models.TextField(blank=True)
    specifications = models.TextField(blank=True)
    warranty = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Short free text such as '1 Year'. Empty means none.",
    )
    origin = models.ForeignKey(
        "origin_api.Origin",
        on_delete=models.SET_NULL,
        related_name="products",
        null=True,
        blank=True,
    )
    brand = models.ForeignKey(
        "product_api.Brand",
        on_delete=models.SET_NULL,
        related_name="products",
        null=True,
        blank=True,
    )
    view_count = models.PositiveBigIntegerField(
        default=0,
        db_index=True,
    )
    is_out_of_stock = models.BooleanField(
        default=False,
        help_text=(
            "Manual staff override marking this product unavailable, "
            "independent of inventory_api's real per-variant stock "
            "tracking. Takes precedence over it: an out-of-stock "
            "product cannot be added to the cart and fails checkout "
            "validation regardless of any tracked variant stock."
        ),
    )
    is_upcoming = models.BooleanField(
        default=False,
        help_text=(
            "Upcoming product: the price is kept for staff but never "
            "sent to storefront API consumers, and the product cannot "
            "be added to the cart or ordered until the flag is cleared."
        ),
    )

    discount_type = models.CharField(
        max_length=12,
        choices=DiscountType.choices,
        null=True,
        blank=True,
        help_text=(
            "Kind of discount on current_selling_price; empty means no "
            "discount. Set only through the discount endpoints."
        ),
    )
    discount_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Amount off (flat) or percent off (percentage).",
    )
    discount_starts_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Scheduled discounts only; the first instant it applies.",
    )
    discount_ends_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Scheduled discounts only; from this instant it no "
                  "longer applies. Empty with no start means permanent.",
    )

    class Meta:
        ordering = ['-view_count', 'id']
        verbose_name = 'Product'
        verbose_name_plural = 'Products'
        indexes = [models.Index(fields=['name'])]
        permissions = [
            ('set_product_discount', 'Can set and remove product discounts'),
        ]
        constraints = [
            models.CheckConstraint(
                name='product_discount_fields_together',
                condition=(
                    models.Q(
                        discount_type__isnull=True,
                        discount_value__isnull=True,
                        discount_starts_at__isnull=True,
                        discount_ends_at__isnull=True,
                    )
                    | models.Q(
                        discount_type__isnull=False,
                        discount_value__isnull=False,
                    )
                ),
            ),
            models.CheckConstraint(
                name='product_discount_value_positive',
                condition=(
                    models.Q(discount_value__isnull=True)
                    | models.Q(discount_value__gt=0)
                ),
            ),
            models.CheckConstraint(
                name='product_discount_percentage_below_100',
                condition=(
                    ~models.Q(discount_type='PERCENTAGE')
                    | models.Q(discount_value__lt=100)
                ),
            ),
            models.CheckConstraint(
                name='product_discount_dates_together',
                condition=(
                    models.Q(
                        discount_starts_at__isnull=True,
                        discount_ends_at__isnull=True,
                    )
                    | models.Q(
                        discount_starts_at__isnull=False,
                        discount_ends_at__isnull=False,
                    )
                ),
            ),
            models.CheckConstraint(
                name='product_discount_end_after_start',
                condition=(
                    models.Q(discount_starts_at__isnull=True)
                    | models.Q(
                        discount_ends_at__gt=models.F('discount_starts_at')
                    )
                ),
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.pk and not self.slug:
            self.slug = self._generate_unique_slug()
        super().save(*args, **kwargs)

    def _generate_unique_slug(self):
        base_slug = slugify(self.name)
        slug = base_slug
        counter = 1

        qs = Product.objects.filter(slug=slug)

        while qs.exists():
            slug = f"{base_slug}-{counter}"
            counter += 1
            qs = Product.objects.filter(slug=slug)

        return slug


class ProductPriceHistory(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='price_histories'
    )
    price = models.DecimalField(max_digits=12, decimal_places=2)
    changed_at = models.DateTimeField(auto_now_add=True)
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    class Meta:
        ordering = ['-changed_at']
        verbose_name = 'Product Price History'
        verbose_name_plural = 'Product Price Histories'


class ProductVariant(TimeStampedModel, SoftDeleteModel):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='variants'
    )
    name = models.CharField(max_length=200, blank=True, null=True)
    sku = models.CharField(max_length=100)
    color = models.CharField(max_length=50, blank=True, null=True)
    size = models.CharField(max_length=50, blank=True, null=True)

    class Meta:
        ordering = ['sku']
        verbose_name = 'Product Variant'
        verbose_name_plural = 'Product Variants'
        indexes = [models.Index(fields=['sku'])]

    def __str__(self):
        return f"{self.sku} ({self.product.name})"
