# system_builder_api/models/builder.py
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Max
from django.utils.text import slugify

from EcommerceBackend.core.models import (
    TimeStampedModel, UserStampedModel, SoftDeleteModel
)
from category_api.models import Category


class Builder(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Builder'
        verbose_name_plural = 'Builders'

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

        qs = Builder.objects.filter(slug=slug)

        while qs.exists():
            slug = f"{base_slug}-{counter}"
            counter += 1
            qs = Builder.objects.filter(slug=slug)

        return slug


class BuilderStepGroup(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    An ordered heading a builder's steps are shown under on the
    storefront (e.g. "Core Components", "Peripherals & Others").
    """
    builder = models.ForeignKey(
        Builder,
        on_delete=models.CASCADE,
        related_name='step_groups',
    )
    name = models.CharField(max_length=100)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['builder', 'display_order', 'name']
        verbose_name = 'Builder Step Group'
        verbose_name_plural = 'Builder Step Groups'
        constraints = [
            models.UniqueConstraint(
                fields=['builder', 'name'],
                condition=models.Q(deleted_at__isnull=True),
                name='unique_active_step_group_name_per_builder',
            ),
        ]

    def __str__(self):
        return f"{self.builder.name} - {self.name}"

    def save(self, *args, **kwargs):
        if not self.pk and not self.display_order:
            self.display_order = self._next_display_order()
        super().save(*args, **kwargs)

    def _next_display_order(self):
        last_order = BuilderStepGroup.objects.filter(
            builder=self.builder,
            deleted_at__isnull=True,
        ).aggregate(Max('display_order'))['display_order__max']
        return (last_order or 0) + 1


class BuilderStep(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    builder = models.ForeignKey(
        Builder,
        on_delete=models.CASCADE,
        related_name='steps',
    )
    group = models.ForeignKey(
        BuilderStepGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='steps',
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_required = models.BooleanField(default=True)
    minimum_quantity = models.PositiveIntegerField(default=1)
    maximum_quantity = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['builder', 'display_order', 'name']
        verbose_name = 'Builder Step'
        verbose_name_plural = 'Builder Steps'
        constraints = [
            models.UniqueConstraint(
                fields=['builder', 'slug'],
                condition=models.Q(deleted_at__isnull=True),
                name='unique_active_step_slug_per_builder',
            ),
            models.CheckConstraint(
                condition=models.Q(maximum_quantity__gte=1),
                name='builder_step_maximum_quantity_gte_1',
            ),
            models.CheckConstraint(
                condition=models.Q(
                    minimum_quantity__lte=models.F('maximum_quantity')
                ),
                name='builder_step_minimum_lte_maximum_quantity',
            ),
        ]

    def __str__(self):
        return f"{self.builder.name} - {self.name}"

    def clean(self):
        super().clean()
        if (
            self.group_id
            and self.builder_id
            and self.group.builder_id != self.builder_id
        ):
            raise ValidationError({
                'group': 'The group must belong to the same builder.'
            })

    def save(self, *args, **kwargs):
        if not self.pk and not self.slug:
            self.slug = self._generate_unique_slug()
        if not self.pk and not self.display_order:
            self.display_order = self._next_display_order()
        super().save(*args, **kwargs)

    def _next_display_order(self):
        # 0 is never a valid position (the reorder action itself rejects
        # a target position below 1), so it doubles as "not yet
        # positioned" here. max(), not count(), so a soft-deleted step
        # never frees up a position number for reuse.
        last_order = BuilderStep.objects.filter(
            builder=self.builder,
            deleted_at__isnull=True,
        ).aggregate(Max('display_order'))['display_order__max']
        return (last_order or 0) + 1

    def _generate_unique_slug(self):
        base_slug = slugify(self.name)
        slug = base_slug
        counter = 1

        qs = BuilderStep.objects.filter(builder=self.builder, slug=slug)

        while qs.exists():
            slug = f"{base_slug}-{counter}"
            counter += 1
            qs = BuilderStep.objects.filter(builder=self.builder, slug=slug)

        return slug


class BuilderStepCategory(TimeStampedModel, SoftDeleteModel):
    builder_step = models.ForeignKey(
        BuilderStep,
        on_delete=models.CASCADE,
        related_name='category_mappings',
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='builder_step_mappings',
    )
    include_descendants = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['builder_step', 'display_order', 'id']
        verbose_name = 'Builder Step Category'
        verbose_name_plural = 'Builder Step Categories'
        constraints = [
            models.UniqueConstraint(
                fields=['builder_step', 'category'],
                condition=models.Q(deleted_at__isnull=True),
                name='unique_active_category_per_builder_step',
            ),
        ]

    def __str__(self):
        return f"{self.builder_step} - {self.category.name}"

    def save(self, *args, **kwargs):
        if not self.pk and not self.display_order:
            self.display_order = self._next_display_order()
        super().save(*args, **kwargs)

    def _next_display_order(self):
        last_order = BuilderStepCategory.objects.filter(
            builder_step=self.builder_step,
            deleted_at__isnull=True,
        ).aggregate(Max('display_order'))['display_order__max']
        return (last_order or 0) + 1
