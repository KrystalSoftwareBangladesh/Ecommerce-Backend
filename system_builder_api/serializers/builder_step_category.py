# system_builder_api/serializers/builder_step_category.py
from rest_framework import serializers

from category_api.models import Category
from category_api.serializers import CategorySummarySerializer

from system_builder_api.models import BuilderStep, BuilderStepCategory


class BuilderStepCategoryListSerializer(serializers.ModelSerializer):
    category = CategorySummarySerializer(read_only=True)

    class Meta:
        model = BuilderStepCategory
        fields = [
            "id",
            "builder_step",
            "category",
            "include_descendants",
            "display_order",
        ]


class BuilderStepCategoryDetailSerializer(BuilderStepCategoryListSerializer):
    class Meta(BuilderStepCategoryListSerializer.Meta):
        fields = BuilderStepCategoryListSerializer.Meta.fields + [
            "created_at",
            "updated_at",
        ]


def _validate_no_duplicate_mapping(attrs, *, instance=None):
    builder_step = attrs.get(
        "builder_step",
        getattr(instance, "builder_step", None),
    )
    category = attrs.get(
        "category",
        getattr(instance, "category", None),
    )

    # Matches the DB constraint exactly (conditioned on deleted_at only),
    # so an inactive-but-not-deleted mapping is still caught here instead
    # of surfacing as an IntegrityError.
    qs = BuilderStepCategory.objects.filter(
        builder_step=builder_step,
        category=category,
        deleted_at__isnull=True,
    )
    if instance is not None:
        qs = qs.exclude(pk=instance.pk)

    if qs.exists():
        raise serializers.ValidationError({
            "category": (
                "This category is already mapped to this builder step."
            )
        })

    return attrs


class BuilderStepCategoryCreateSerializer(serializers.ModelSerializer):
    builder_step = serializers.PrimaryKeyRelatedField(
        queryset=BuilderStep.objects.filter(deleted_at__isnull=True),
    )
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(deleted_at__isnull=True),
    )

    class Meta:
        model = BuilderStepCategory
        fields = [
            "id",
            "builder_step",
            "category",
            "include_descendants",
            "display_order",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        return _validate_no_duplicate_mapping(attrs)


class BuilderStepCategoryUpdateSerializer(serializers.ModelSerializer):
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(deleted_at__isnull=True),
        required=False,
    )

    class Meta:
        model = BuilderStepCategory
        fields = [
            "id",
            "category",
            "include_descendants",
            "display_order",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        return _validate_no_duplicate_mapping(attrs, instance=self.instance)


class BuilderStepCategoryReorderSerializer(serializers.Serializer):
    display_order = serializers.IntegerField(min_value=1)
