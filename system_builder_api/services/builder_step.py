# system_builder_api/services/builder_step.py
from django.db import transaction
from django.db.models import F
from rest_framework.exceptions import ValidationError

from system_builder_api.models import BuilderStep


def delete_builder_step(*, builder_step: BuilderStep) -> None:
    """
    Soft-delete a builder step if it has no active category mapping.
    """
    has_active_mappings = builder_step.category_mappings.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    if has_active_mappings:
        raise ValidationError({
            "category_mappings": (
                "Cannot delete this step because it has one or more "
                "active category mappings."
            )
        })

    builder_step.soft_delete()


def reorder_builder_step(
    *,
    builder_step: BuilderStep,
    new_order: int,
    user=None,
) -> BuilderStep:
    """
    Move a builder step to ``new_order`` among its builder's other
    steps, shifting the affected siblings' ``display_order`` values.
    """
    if new_order < 1:
        raise ValidationError({
            "display_order": "Display order must be greater than 0."
        })

    with transaction.atomic():
        siblings = BuilderStep.objects.filter(
            deleted_at__isnull=True,
            builder_id=builder_step.builder_id,
        )

        sibling_count = siblings.exclude(
            pk=builder_step.pk,
        ).count() + 1

        if new_order > sibling_count:
            new_order = sibling_count

        current_order = builder_step.display_order

        if current_order == new_order:
            return builder_step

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

        builder_step.display_order = new_order
        builder_step.updated_by = user

        builder_step.save(
            update_fields=[
                "display_order",
                "updated_by",
                "updated_at",
            ]
        )

    return builder_step
