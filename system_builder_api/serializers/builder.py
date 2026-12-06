# system_builder_api/serializers/builder.py
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from EcommerceBackend.core.serializers.fields import LowercaseSlugField
from system_builder_api.models import Builder


class BuilderListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Builder
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "is_active",
        ]


class BuilderDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Builder
        fields = [
            "id",
            "name",
            "slug",
            "description",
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


class BuilderCreateSerializer(serializers.ModelSerializer):
    slug = LowercaseSlugField(
        max_length=100,
        required=False,
        allow_blank=True,
        default=None,
        validators=[UniqueValidator(queryset=Builder.objects.all())],
    )

    class Meta:
        model = Builder
        fields = [
            "id",
            "name",
            "slug",
            "description",
        ]
        read_only_fields = ["id"]

    def create(self, validated_data):
        if not validated_data.get("slug"):
            validated_data.pop("slug", None)
        return super().create(validated_data)


class BuilderUpdateSerializer(serializers.ModelSerializer):
    slug = LowercaseSlugField(
        max_length=100,
        required=False,
        allow_blank=True,
        validators=[UniqueValidator(queryset=Builder.objects.all())],
    )

    class Meta:
        model = Builder
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "is_active",
        ]
        read_only_fields = ["id"]
