# blog_api/admin.py
from django import forms
from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import reverse

from rest_framework.exceptions import (
    ValidationError as RestValidationError,
)

from blog_api.models import BlogPost, BlogTag
from blog_api.services import (
    delete_blog_tag,
    normalize_blog_tag_name,
)


class BlogTagAdminForm(forms.ModelForm):
    """The admin enforces the same tag name rules as the API."""

    class Meta:
        model = BlogTag
        fields = ['name', 'is_active']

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
        'legacy_id',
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

    def delete_view(self, request, object_id, extra_context=None):
        if request.method == 'POST':
            tag = self.get_object(request, object_id)

            if tag is not None and tag.posts.exists():
                self.message_user(
                    request,
                    'This tag is assigned to one or more blog posts '
                    'and cannot be deleted.',
                    level=messages.ERROR,
                )
                opts = self.model._meta
                return HttpResponseRedirect(
                    reverse(
                        f'admin:{opts.app_label}_{opts.model_name}_change',
                        args=[object_id],
                    )
                )

        return super().delete_view(request, object_id, extra_context)

    def delete_model(self, request, obj):
        delete_blog_tag(tag=obj, user=request.user)

    def delete_queryset(self, request, queryset):
        blocked = []

        for tag in queryset:
            if tag.posts.exists():
                blocked.append(tag.name)
                continue

            delete_blog_tag(tag=tag, user=request.user)

        if blocked:
            self.message_user(
                request,
                'Not deleted (assigned to blog posts): '
                + ', '.join(blocked),
                level=messages.WARNING,
            )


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
        ('Summary', {
            'fields': ('summary',),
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
