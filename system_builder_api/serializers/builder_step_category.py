# system_builder_api/serializers/builder_step_category.py
from rest_framework import serializers

from category_api.models import Category
from category_api.serializers import CategorySummarySerializer

from system_builder_api.models import BuilderStep, BuilderStepCategory
from system_builder_api.services.builder_step_category import (
    create_builder_step_categories,
)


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
            "is_active",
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


def _validate_no_duplicate_mappings(attrs, categories):
    builder_step = attrs["builder_step"]
    category_ids = [category.pk for category in categories]

    existing_ids = set(
        BuilderStepCategory.objects.filter(
            builder_step=builder_step,
            category_id__in=category_ids,
            deleted_at__isnull=True,
        ).values_list("category_id", flat=True)
    )

    if existing_ids:
        raise serializers.ValidationError({
            "categories": (
                "These categories are already mapped to this "
                "builder step: {0}.".format(
                    ", ".join(str(pk) for pk in sorted(existing_ids))
                )
            )
        })

    return attrs


class BuilderStepCategoryCreateSerializer(serializers.ModelSerializer):
    builder_step = serializers.PrimaryKeyRelatedField(
        queryset=BuilderStep.objects.filter(deleted_at__isnull=True),
    )
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(deleted_at__isnull=True),
        required=False,
    )
    categories = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.filter(deleted_at__isnull=True),
        many=True,
        required=False,
        allow_empty=False,
    )

    class Meta:
        model = BuilderStepCategory
        fields = [
            "id",
            "builder_step",
            "category",
            "categories",
            "include_descendants",
            "display_order",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        category = attrs.get("category")
        categories = attrs.get("categories")

        if bool(category) == bool(categories):
            raise serializers.ValidationError({
                "categories": (
                    "Provide exactly one of `category` (a single "
                    "mapping) or `categories` (multiple mappings)."
                )
            })

        if categories is None:
            return _validate_no_duplicate_mapping(attrs)

        category_ids = [cat.pk for cat in categories]
        if len(category_ids) != len(set(category_ids)):
            raise serializers.ValidationError({
                "categories": "Duplicate categories in request."
            })

        if attrs.get("display_order"):
            raise serializers.ValidationError({
                "display_order": (
                    "display_order is not supported when creating "
                    "multiple categories at once; reorder the "
                    "mappings afterwards instead."
                )
            })

        return _validate_no_duplicate_mappings(attrs, categories)

    def create(self, validated_data):
        categories = validated_data.pop("categories", None)
        if categories is not None:
            return create_builder_step_categories(
                builder_step=validated_data["builder_step"],
                categories=categories,
                include_descendants=validated_data.get(
                    "include_descendants", True
                ),
            )
        return BuilderStepCategory.objects.create(**validated_data)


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
            "is_active",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        return _validate_no_duplicate_mapping(attrs, instance=self.instance)


class BuilderStepCategoryReorderSerializer(serializers.Serializer):
    display_order = serializers.IntegerField(min_value=1)
