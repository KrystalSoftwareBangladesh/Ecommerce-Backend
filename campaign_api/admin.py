# campaign_api/admin.py
from django.contrib import admin

from campaign_api.models import Campaign, CampaignProduct, CampaignSelection


class CampaignSelectionInline(admin.TabularInline):
    model = CampaignSelection
    extra = 0
    raw_id_fields = ('product', 'category', 'brand')


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'state', 'start_at', 'end_at',
                    'discount_type', 'discount_value')
    list_filter = ('state',)
    search_fields = ('name', 'slug')
    raw_id_fields = ('cms_page',)
    filter_horizontal = ('banners',)
    inlines = [CampaignSelectionInline]

    def has_delete_permission(self, request, obj=None):
        # Deleting would cascade past the service rules (a published
        # campaign is cancelled, not deleted); the API owns deletion.
        return False


@admin.register(CampaignProduct)
class CampaignProductAdmin(admin.ModelAdmin):
    list_display = ('campaign', 'product', 'is_manual')
    raw_id_fields = ('campaign', 'product')

    def has_delete_permission(self, request, obj=None):
        return False
