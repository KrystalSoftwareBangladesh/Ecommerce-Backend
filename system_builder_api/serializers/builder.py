# system_builder_api/serializers/builder.py
from rest_framework import serializers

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
    slug = serializers.SlugField(
        required=False,
        allow_blank=True,
        default=None,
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
