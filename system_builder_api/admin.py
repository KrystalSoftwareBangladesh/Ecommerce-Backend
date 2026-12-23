# system_builder_api/admin.py
from django.contrib import admin

from system_builder_api.models import (
    Builder,
    BuilderStep,
    BuilderStepCategory,
    BuilderStepGroup,
)


class NoAdminDeleteMixin:
    """
    Removes every hard-delete path from the Django admin (the delete
    button, the bulk action and inline delete boxes). Deleting goes
    through the guarded API services (`delete_builder` and friends); the
    default admin delete would cascade past their dependency checks
    (issue #861).
    """

    def has_delete_permission(self, request, obj=None):
        return False


class BuilderStepCategoryInline(NoAdminDeleteMixin, admin.TabularInline):
    model = BuilderStepCategory
    extra = 1
    fields = ("category", "include_descendants", "display_order", "is_active")


class BuilderStepInline(NoAdminDeleteMixin, admin.TabularInline):
    model = BuilderStep
    extra = 0
    fields = (
        "name", "group", "display_order", "is_required",
        "minimum_quantity", "maximum_quantity", "is_active",
    )
    show_change_link = True


class BuilderStepGroupInline(NoAdminDeleteMixin, admin.TabularInline):
    model = BuilderStepGroup
    extra = 0
    fields = ("name", "display_order", "is_active")


@admin.register(Builder)
class BuilderAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ("created_at", "updated_at")
    inlines = [BuilderStepGroupInline, BuilderStepInline]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(deleted_at__isnull=True)

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(BuilderStep)
class BuilderStepAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = (
        "name", "builder", "group", "display_order", "is_required",
        "minimum_quantity", "maximum_quantity", "is_active",
    )
    list_filter = ("builder", "group", "is_active", "is_required")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ("created_at", "updated_at")
    inlines = [BuilderStepCategoryInline]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(deleted_at__isnull=True)

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(BuilderStepCategory)
class BuilderStepCategoryAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = (
        "builder_step", "category", "include_descendants",
        "display_order", "is_active",
    )
    list_filter = ("is_active", "include_descendants")
    search_fields = ("category__name", "builder_step__name")
    readonly_fields = ("created_at", "updated_at")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(deleted_at__isnull=True)


@admin.register(BuilderStepGroup)
class BuilderStepGroupAdmin(NoAdminDeleteMixin, admin.ModelAdmin):
    list_display = ("name", "builder", "display_order", "is_active")
    list_filter = ("builder", "is_active")
    search_fields = ("name",)
    readonly_fields = ("created_at", "updated_at")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(deleted_at__isnull=True)

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
