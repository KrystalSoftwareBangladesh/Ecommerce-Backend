# price_watch_api/admin.py
from django.contrib import admin

from price_watch_api.models import (
    Competitor,
    CompetitorProductLink,
    CompetitorPriceSnapshot,
)


@admin.register(Competitor)
class CompetitorAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'website', 'fetcher_type', 'is_active', 'created_at',
    )
    list_filter = ('fetcher_type', 'is_active')
    search_fields = ('name', 'website')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(CompetitorProductLink)
class CompetitorProductLinkAdmin(admin.ModelAdmin):
    list_display = (
        'product', 'competitor', 'url', 'is_active', 'created_at',
    )
    list_filter = ('competitor', 'is_active')
    search_fields = ('product__name', 'url')
    readonly_fields = ('created_at', 'updated_at', 'created_by', 'updated_by')


@admin.register(CompetitorPriceSnapshot)
class CompetitorPriceSnapshotAdmin(admin.ModelAdmin):
    list_display = (
        'link', 'status', 'price', 'regular_price', 'http_status',
        'fetched_at',
    )
    list_filter = ('status',)
    search_fields = ('link__product__name', 'link__url')
    readonly_fields = (
        'link', 'price', 'regular_price', 'currency', 'status',
        'http_status', 'error_message', 'fetched_at', 'created_at',
        'updated_at',
    )

    def has_add_permission(self, request):
        # Snapshots are written by the fetcher only - history is
        # immutable observability data.
        return False

    def has_delete_permission(self, request, obj=None):
        return False
