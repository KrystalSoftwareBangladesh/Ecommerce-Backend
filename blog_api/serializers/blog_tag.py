# blog_api/serializers/blog_tag.py
from rest_framework import serializers

from blog_api.models import BlogTag
from blog_api.services import (
    create_blog_tag,
    normalize_blog_tag_name,
    update_blog_tag,
)


class BlogTagSummarySerializer(serializers.ModelSerializer):
    """Compact tag representation nested inside blog post payloads."""

    class Meta:
        model = BlogTag
        fields = [
            'id',
            'name',
            'slug',
        ]


class BlogTagCountSerializer(serializers.Serializer):
    """A blog tag with the number of blog posts on it."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    slug = serializers.SlugField(read_only=True)
    blog_post_count = serializers.IntegerField(read_only=True)


class BlogTagFixedNameSerializer(serializers.Serializer):
    """One tag whose name was rewritten by a name-fix run."""

    id = serializers.IntegerField(read_only=True)
    old_name = serializers.CharField(read_only=True)
    new_name = serializers.CharField(read_only=True)


class BlogTagSkippedNameSerializer(serializers.Serializer):
    """One tag a name-fix run left untouched, and why."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)


class BlogTagNameNotFoundSerializer(serializers.Serializer):
    """One id or slug a scoped name-fix run could not match to a tag."""

    identifier = serializers.CharField(read_only=True)
    type = serializers.ChoiceField(
        choices=['id', 'slug'],
        read_only=True,
    )


class BlogTagFixNamesResultSerializer(serializers.Serializer):
    """Summary of a bulk tag name-fix run."""

    fixed = BlogTagFixedNameSerializer(many=True, read_only=True)
    skipped = BlogTagSkippedNameSerializer(many=True, read_only=True)
    not_found = BlogTagNameNotFoundSerializer(many=True, read_only=True)


class BlogTagListSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlogTag
        fields = [
            'id',
            'name',
            'slug',
            'is_active',
            'created_at',
        ]


class BlogTagDetailSerializer(serializers.ModelSerializer):
    created_by = serializers.StringRelatedField(read_only=True)
    updated_by = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = BlogTag
        fields = [
            'id',
            'name',
            'slug',
            'legacy_id',
            'is_active',
            'created_at',
            'updated_at',
            'created_by',
            'updated_by',
        ]


class BlogTagCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlogTag
        fields = [
            'id',
            'name',
            'slug',
        ]
        read_only_fields = [
            'id',
            'slug',
        ]

    def validate_name(self, value):
        value = normalize_blog_tag_name(raw_name=value)

        if BlogTag.objects.filter(name__iexact=value).exists():
            raise serializers.ValidationError(
                'A blog tag with this name already exists.'
            )
        return value

    def create(self, validated_data):
        return create_blog_tag(
            validated_data=validated_data,
            user=self.context['request'].user,
        )


class BlogTagUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlogTag
        fields = [
            'id',
            'name',
            'slug',
        ]
        read_only_fields = [
            'id',
            'slug',
        ]

    def validate_name(self, value):
        value = normalize_blog_tag_name(raw_name=value)

        qs = BlogTag.objects.filter(name__iexact=value)

        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if qs.exists():
            raise serializers.ValidationError(
                'A blog tag with this name already exists.'
            )
        return value

    def update(self, instance, validated_data):
        return update_blog_tag(
            tag=instance,
            validated_data=validated_data,
            user=self.context['request'].user,
        )
