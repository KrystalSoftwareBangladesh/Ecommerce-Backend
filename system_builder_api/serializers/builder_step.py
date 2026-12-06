# system_builder_api/serializers/builder_step.py
from rest_framework import serializers

from EcommerceBackend.core.serializers.fields import LowercaseSlugField
from system_builder_api.models import Builder, BuilderStep, BuilderStepGroup


def _validate_quantity_rules(attrs, *, instance=None):
    is_required = attrs.get(
        "is_required",
        getattr(instance, "is_required", True),
    )
    minimum_quantity = attrs.get(
        "minimum_quantity",
        getattr(instance, "minimum_quantity", 1),
    )
    maximum_quantity = attrs.get(
        "maximum_quantity",
        getattr(instance, "maximum_quantity", 1),
    )

    errors = {}

    if maximum_quantity < 1:
        errors["maximum_quantity"] = (
            "Maximum quantity must be at least 1."
        )

    if minimum_quantity > maximum_quantity:
        errors["minimum_quantity"] = (
            "Minimum quantity cannot be greater than maximum quantity."
        )

    if is_required and minimum_quantity < 1:
        errors["minimum_quantity"] = (
            "A required step needs a minimum quantity of at least 1."
        )

    if errors:
        raise serializers.ValidationError(errors)

    return attrs


def _validate_unique_slug(*, builder, slug, instance=None):
    # The (builder, slug) UniqueConstraint is conditioned on
    # deleted_at__isnull=True, so DRF's automatic unique-together
    # validator does not cover it (it skips conditional constraints) -
    # without this check a true duplicate reaches the database as an
    # uncaught IntegrityError instead of a 400.
    if not slug:
        return
    qs = BuilderStep.objects.filter(
        builder=builder, slug=slug, deleted_at__isnull=True,
    )
    if instance is not None:
        qs = qs.exclude(pk=instance.pk)
    if qs.exists():
        raise serializers.ValidationError({
            "slug": "A step with this slug already exists for this builder."
        })


def _validate_group_builder(*, group, builder):
    if group is not None and group.builder_id != builder.pk:
        raise serializers.ValidationError({
            "group": "The group must belong to the same builder as the step."
        })


def _group_field():
    return serializers.PrimaryKeyRelatedField(
        queryset=BuilderStepGroup.objects.filter(deleted_at__isnull=True),
        required=False,
        allow_null=True,
    )


class BuilderStepListSerializer(serializers.ModelSerializer):
    class Meta:
        model = BuilderStep
        fields = [
            "id",
            "builder",
            "group",
            "name",
            "slug",
            "display_order",
            "is_required",
            "minimum_quantity",
            "maximum_quantity",
            "is_active",
        ]


class BuilderStepDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = BuilderStep
        fields = [
            "id",
            "builder",
            "group",
            "name",
            "slug",
            "description",
            "display_order",
            "is_required",
            "minimum_quantity",
            "maximum_quantity",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "is_active",
            "created_at",
            "updated_at",
        ]


class BuilderStepCreateSerializer(serializers.ModelSerializer):
    slug = LowercaseSlugField(
        max_length=100,
        required=False,
        allow_blank=True,
        default=None,
    )
    builder = serializers.PrimaryKeyRelatedField(
        queryset=Builder.objects.filter(deleted_at__isnull=True),
    )
    group = _group_field()

    class Meta:
        model = BuilderStep
        fields = [
            "id",
            "builder",
            "group",
            "name",
            "slug",
            "description",
            "display_order",
            "is_required",
            "minimum_quantity",
            "maximum_quantity",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        attrs = _validate_quantity_rules(attrs)
        _validate_unique_slug(
            builder=attrs["builder"], slug=attrs.get("slug"),
        )
        _validate_group_builder(
            group=attrs.get("group"), builder=attrs["builder"],
        )
        return attrs

    def create(self, validated_data):
        if not validated_data.get("slug"):
            validated_data.pop("slug", None)
        return super().create(validated_data)


class BuilderStepUpdateSerializer(serializers.ModelSerializer):
    slug = LowercaseSlugField(
        max_length=100,
        required=False,
        allow_blank=True,
    )
    group = _group_field()

    class Meta:
        model = BuilderStep
        fields = [
            "id",
            "group",
            "name",
            "slug",
            "description",
            "display_order",
            "is_required",
            "minimum_quantity",
            "maximum_quantity",
            "is_active",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        attrs = _validate_quantity_rules(attrs, instance=self.instance)
        _validate_unique_slug(
            builder=self.instance.builder,
            slug=attrs.get("slug", self.instance.slug),
            instance=self.instance,
        )
        if "group" in attrs:
            _validate_group_builder(
                group=attrs["group"], builder=self.instance.builder,
            )
        return attrs


class BuilderStepReorderSerializer(serializers.Serializer):
    display_order = serializers.IntegerField(min_value=1)
