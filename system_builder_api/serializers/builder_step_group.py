# system_builder_api/serializers/builder_step_group.py
from rest_framework import serializers

from system_builder_api.models import Builder, BuilderStepGroup


def _validate_unique_name(*, builder, name, instance=None):
    # The (builder, name) UniqueConstraint is conditioned on
    # deleted_at__isnull=True, which DRF's unique-together validator
    # skips, so a duplicate would otherwise surface as an IntegrityError.
    # Case-insensitive, so "Core" and "core" are not two groups.
    if not name:
        return
    qs = BuilderStepGroup.objects.filter(
        builder=builder, name__iexact=name.strip(), deleted_at__isnull=True,
    )
    if instance is not None:
        qs = qs.exclude(pk=instance.pk)
    if qs.exists():
        raise serializers.ValidationError({
            "name": "A group with this name already exists for this builder."
        })


class BuilderStepGroupListSerializer(serializers.ModelSerializer):
    class Meta:
        model = BuilderStepGroup
        fields = [
            "id",
            "builder",
            "name",
            "display_order",
            "is_active",
        ]


class BuilderStepGroupDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = BuilderStepGroup
        fields = [
            "id",
            "builder",
            "name",
            "display_order",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class BuilderStepGroupCreateSerializer(serializers.ModelSerializer):
    builder = serializers.PrimaryKeyRelatedField(
        queryset=Builder.objects.filter(deleted_at__isnull=True),
    )

    class Meta:
        model = BuilderStepGroup
        fields = [
            "id",
            "builder",
            "name",
            "display_order",
        ]
        read_only_fields = ["id"]
        extra_kwargs = {"display_order": {"required": False}}

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        _validate_unique_name(builder=attrs["builder"], name=attrs["name"])
        return attrs


class BuilderStepGroupUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BuilderStepGroup
        fields = [
            "id",
            "name",
            "display_order",
            "is_active",
        ]
        read_only_fields = ["id"]

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        _validate_unique_name(
            builder=self.instance.builder,
            name=attrs.get("name", self.instance.name),
            instance=self.instance,
        )
        return attrs
