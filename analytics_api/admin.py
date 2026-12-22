# analytics_api/admin.py
from django.contrib import admin

from analytics_api.models import VisitorHeartbeat


@admin.register(VisitorHeartbeat)
class VisitorHeartbeatAdmin(admin.ModelAdmin):
    """
    Read-only: rows are written only by the public heartbeat endpoint,
    matching RequestLogAdmin's pattern for another write-only log model.
    """
    list_display = ('session_id', 'updated_at', 'created_at')
    search_fields = ('session_id',)
    ordering = ('-updated_at',)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
