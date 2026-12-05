# system_builder_api/services/builder.py
from rest_framework.exceptions import ValidationError

from system_builder_api.models import Builder


def delete_builder(*, builder: Builder) -> None:
    """
    Soft-delete a builder if it has no active steps.
    """
    has_active_steps = builder.steps.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    if has_active_steps:
        raise ValidationError({
            "steps": (
                "Cannot delete this builder because it has one or "
                "more active steps."
            )
        })

    builder.soft_delete()
