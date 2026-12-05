# system_builder_api/services/builder_step_category.py
from django.db import transaction
from django.db.models import F
from rest_framework.exceptions import ValidationError

from system_builder_api.models import BuilderStepCategory


def create_builder_step_categories(
    *,
    builder_step,
    categories,
    include_descendants: bool = True,
) -> list:
    """
    Create one ``BuilderStepCategory`` mapping per category, atomically,
    in the order given. Each mapping gets the next available
    ``display_order`` for the step via the model's own ``save()``, the
    same as a sequence of single creates would.
    """
    with transaction.atomic():
        return [
            BuilderStepCategory.objects.create(
                builder_step=builder_step,
                category=category,
                include_descendants=include_descendants,
            )
            for category in categories
        ]


def reorder_builder_step_category(
    *,
    mapping: BuilderStepCategory,
    new_order: int,
    user=None,
) -> BuilderStepCategory:
    """
    Move a category mapping to ``new_order`` among the other mappings
    of the same builder step, shifting the affected siblings'
    ``display_order`` values.
    """
    if new_order < 1:
        raise ValidationError({
            "display_order": "Display order must be greater than 0."
        })

    with transaction.atomic():
        siblings = BuilderStepCategory.objects.filter(
            deleted_at__isnull=True,
            builder_step_id=mapping.builder_step_id,
        )

        sibling_count = siblings.exclude(
            pk=mapping.pk,
        ).count() + 1

        if new_order > sibling_count:
            new_order = sibling_count

        current_order = mapping.display_order

        if current_order == new_order:
            return mapping

        if new_order < current_order:
            siblings.filter(
                display_order__gte=new_order,
                display_order__lt=current_order,
            ).update(
                display_order=F("display_order") + 1,
            )
        else:
            siblings.filter(
                display_order__gt=current_order,
                display_order__lte=new_order,
            ).update(
                display_order=F("display_order") - 1,
            )

        mapping.display_order = new_order

        mapping.save(
            update_fields=[
                "display_order",
                "updated_at",
            ]
        )

    return mapping
