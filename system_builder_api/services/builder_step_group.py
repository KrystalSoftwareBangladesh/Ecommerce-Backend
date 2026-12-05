# system_builder_api/services/builder_step_group.py
from django.db import transaction

from system_builder_api.models import BuilderStepGroup


def delete_builder_step_group(*, builder_step_group: BuilderStepGroup) -> None:
    """
    Soft-delete a step group. Its steps are kept and moved to "no group"
    rather than blocking the delete or removing the steps.
    """
    with transaction.atomic():
        builder_step_group.steps.update(group=None)
        builder_step_group.soft_delete()
