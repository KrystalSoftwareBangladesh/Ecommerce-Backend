# campaign_api/admin.py
"""Django admin for campaigns.

The service layer owns the lifecycle and the "one published campaign per
product" rule, so the admin cannot publish, cancel, move dates or rewrite
the stored product list: state, schedule, rule and publishing fields are
read-only, the selection is editable only on a draft, and the stored
product rows are read-only.
"""
from django.contrib import admin

from campaign_api.constants import CampaignState
from campaign_api.models import Campaign, CampaignProduct, CampaignSelection


class CampaignSelectionInline(admin.TabularInline):
    model = CampaignSelection
    extra = 0
    raw_id_fields = ('product', 'category', 'brand')

    def _draft(self, obj):
        return obj is None or obj.state == CampaignState.DRAFT

    def has_add_permission(self, request, obj=None):
        return self._draft(obj) and super().has_add_permission(
            request, obj)

    def has_change_permission(self, request, obj=None):
        return self._draft(obj) and super().has_change_permission(
            request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._draft(obj) and super().has_delete_permission(
            request, obj)


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'state', 'start_at', 'end_at',
                    'discount_type', 'discount_value')
    list_filter = ('state',)
    search_fields = ('name', 'slug')
    raw_id_fields = ('cms_page',)
    filter_horizontal = ('banners',)
    inlines = [CampaignSelectionInline]
    readonly_fields = (
        'state', 'start_at', 'end_at', 'discount_type', 'discount_value',
        'published_at', 'published_by', 'cancelled_at', 'cancelled_by',
        'is_active', 'deleted_at',
    )

    def has_add_permission(self, request):
        # Campaigns are created through the API, which always makes a
        # draft with a validated rule.
        return False

    def has_delete_permission(self, request, obj=None):
        # Deleting would cascade past the service rules (a published
        # campaign is cancelled, not deleted); the API owns deletion.
        return False


@admin.register(CampaignProduct)
class CampaignProductAdmin(admin.ModelAdmin):
    list_display = ('campaign', 'product', 'is_manual')
    raw_id_fields = ('campaign', 'product')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
