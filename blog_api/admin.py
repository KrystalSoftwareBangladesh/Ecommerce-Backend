# blog_api/admin.py
from django import forms
from django.contrib import admin

from rest_framework.exceptions import (
    ValidationError as RestValidationError,
)

from blog_api.models import BlogPost, BlogTag
from blog_api.services import normalize_blog_tag_name


class BlogTagAdminForm(forms.ModelForm):
    """The admin enforces the same tag name rules as the API."""

    class Meta:
        model = BlogTag
        fields = ['name', 'legacy_id', 'is_active']

    def clean_name(self):
        try:
            name = normalize_blog_tag_name(
                raw_name=self.cleaned_data['name'],
            )
        except RestValidationError as exc:
            raise forms.ValidationError(exc.detail)

        qs = BlogTag.objects.filter(name__iexact=name)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(
                'A blog tag with this name already exists.'
            )
        return name


@admin.register(BlogTag)
class BlogTagAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'slug',
        'legacy_id',
        'is_active',
        'created_at',
    )
    list_filter = (
        'is_active',
    )
    search_fields = (
        'name',
        'slug',
    )
    form = BlogTagAdminForm
    readonly_fields = (
        'slug',
        'created_by',
        'updated_by',
        'created_at',
        'updated_at',
        'deleted_at',
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user

        super().save_model(request, obj, form, change)


@admin.register(BlogPost)
class BlogPostAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'slug',
        'author',
        'status',
        'published_at',
        'is_active',
        'updated_at',
    )
    list_filter = (
        'status',
        'is_active',
        'author',
    )
    search_fields = (
        'title',
        'slug',
        'content',
        'seo_title',
        'seo_description',
        'seo_focus_keyword',
    )
    autocomplete_fields = (
        'tags',
    )
    filter_horizontal = (
        'categories',
    )
    list_select_related = ('author',)
    date_hierarchy = 'published_at'
    ordering = ('-published_at', '-created_at')
    fieldsets = (
        ('Content', {
            'fields': (
                'title',
                'slug',
                'content',
                'author',
            ),
        }),
        ('Publication', {
            'fields': (
                'status',
                'published_at',
                'view_count',
            ),
            'description': 'Read-only. Publication state is changed '
                           'through the publish and unpublish endpoints '
                           'so the two stay consistent.',
        }),
        ('Featured image', {
            'fields': (
                'featured_image',
                'featured_image_alt_text',
            ),
        }),
        ('Taxonomy', {
            'fields': (
                'categories',
                'tags',
            ),
        }),
        ('SEO', {
            'fields': (
                'seo_title',
                'seo_description',
                'seo_focus_keyword',
                'seo_noindex',
                'seo_nofollow',
            ),
        }),
        ('Migration', {
            'fields': (
                'legacy_id',
            ),
            'classes': ('collapse',),
        }),
        ('Audit trail', {
            'fields': (
                'created_by',
                'updated_by',
                'created_at',
                'updated_at',
            ),
            'classes': ('collapse',),
        }),
        ('Soft delete', {
            'fields': (
                'is_active',
                'deleted_at',
            ),
            'classes': ('collapse',),
        }),
    )
    readonly_fields = (
        'slug',
        'status',
        'published_at',
        'view_count',
        'created_by',
        'updated_by',
        'created_at',
        'updated_at',
        'deleted_at',
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            'categories',
            'tags',
        )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user

        super().save_model(request, obj, form, change)
