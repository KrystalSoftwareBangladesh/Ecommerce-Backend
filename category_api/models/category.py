# category_api/models/category.py
from django.db import models
from django.db.models.functions import Lower
from django.utils.text import slugify

from EcommerceBackend.core.models import (
    TimeStampedModel, UserStampedModel, SoftDeleteModel
)


class Category(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, blank=True, null=True)
    short_description_title = models.CharField(
        max_length=255, blank=True, null=True
    )
    short_description = models.TextField(blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    legacy_id = models.BigIntegerField(
        unique=True,
        null=True,
        blank=True,
        db_index=True,
    )
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='subcategories'
    )
    display_order = models.PositiveIntegerField(
        default=0,
        help_text='Display order for this category'
    )
    show_in_menu = models.BooleanField(
        default=False,
        db_index=True,
        help_text='Show this category in the storefront navigation menu'
    )
    # Featured category configuration
    is_featured = models.BooleanField(
        default=False,
        db_index=True,
    )

    featured_display_order = models.PositiveIntegerField(
        default=0,
    )

    featured_icon = models.FileField(
        upload_to="categories/featured-icons/",
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = 'Category'
        verbose_name_plural = 'Categories'
        ordering = ['display_order', 'name']
        permissions = [
            ('mark_category_as_menu', 'Can mark category as menu'),
            ('remove_category_from_menu', 'Can remove category from menu'),
            ("mark_category_as_featured", "Can mark category as featured",),
            ("remove_category_from_featured", "Can remove category from featured",),    # noqa
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['name', 'parent'],
                name='unique_name_per_parent'
            ),
            # Slugs are looked up on their own (detail/menu actions, the
            # path endpoint, storefront URLs), so they are unique across
            # every category, deleted ones included, ignoring case.
            models.UniqueConstraint(
                Lower('slug'),
                name='unique_category_slug_ci'
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.pk and not self.slug:
            self.slug = self._generate_unique_slug()

        super().save(*args, **kwargs)

    def _generate_unique_slug(self):
        base_slug = slugify(self.name) or 'category'
        slug = base_slug
        counter = 1

        while Category.objects.filter(slug__iexact=slug).exists():
            slug = f"{base_slug}-{counter}"
            counter += 1

        return slug
