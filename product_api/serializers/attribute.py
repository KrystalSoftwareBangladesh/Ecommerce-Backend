# product_api/serializers/attribute.py
from rest_framework import serializers

from product_api.models import Attribute, AttributeValue
from product_api.models.attribute import normalize_attribute_value


class AttributeListSerializer(serializers.ModelSerializer):
    values_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Attribute
        fields = [
            "id",
            "name",
            "slug",
            "group",
            "unit",
            "is_filterable",
            "display_order",
            "values_count",
        ]


class AttributeDetailSerializer(serializers.ModelSerializer):
    values_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Attribute
        fields = [
            "id",
            "name",
            "slug",
            "group",
            "unit",
            "is_filterable",
            "display_order",
            "values_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AttributeCreateUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attribute
        fields = [
            "id",
            "name",
            "slug",
            "group",
            "unit",
            "is_filterable",
            "display_order",
        ]
        read_only_fields = ["id", "slug"]
        extra_kwargs = {"display_order": {"required": False}}

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        # The case-insensitive UniqueConstraint is conditioned on
        # deleted_at__isnull=True, which DRF's validators skip.
        qs = Attribute.objects.filter(
            name__iexact=value, deleted_at__isnull=True,
        )
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "An attribute with this name already exists."
            )
        return value

    def validate_group(self, value):
        return value.strip()

    def validate_unit(self, value):
        return value.strip()


class AttributeValueListSerializer(serializers.ModelSerializer):
    product_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = AttributeValue
        fields = [
            "id",
            "attribute",
            "value",
            "slug",
            "numeric_value",
            "display_order",
            "product_count",
        ]


class AttributeValueDetailSerializer(serializers.ModelSerializer):
    product_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = AttributeValue
        fields = [
            "id",
            "attribute",
            "value",
            "slug",
            "numeric_value",
            "display_order",
            "product_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AttributeValueCreateSerializer(serializers.ModelSerializer):
    """
    Input for get-or-create: an existing value with the same normalized
    form is returned instead of creating a duplicate.
    """
    attribute = serializers.PrimaryKeyRelatedField(
        queryset=Attribute.objects.filter(deleted_at__isnull=True),
    )

    class Meta:
        model = AttributeValue
        fields = ["id", "attribute", "value"]
        read_only_fields = ["id"]

    def validate_value(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value


class AttributeValueUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttributeValue
        fields = ["id", "value", "display_order"]
        read_only_fields = ["id"]

    def validate_value(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        duplicate = AttributeValue.objects.filter(
            attribute=self.instance.attribute,
            normalized_value=normalize_attribute_value(value),
            deleted_at__isnull=True,
        ).exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise serializers.ValidationError(
                "This attribute already has this value."
            )
        return value


class ProductAttributeValueItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    value = serializers.CharField()
    slug = serializers.CharField()


class ProductAttributeSerializer(serializers.Serializer):
    """One attribute of a product with the product's values for it."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    slug = serializers.CharField()
    group = serializers.CharField()
    unit = serializers.CharField()
    is_filterable = serializers.BooleanField()
    values = ProductAttributeValueItemSerializer(many=True)


class AttributeFacetValueSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    value = serializers.CharField()
    slug = serializers.CharField()
    count = serializers.IntegerField()
    selected = serializers.BooleanField()


class AttributeFacetSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    slug = serializers.CharField()
    group = serializers.CharField()
    unit = serializers.CharField()
    values = AttributeFacetValueSerializer(many=True)
