# sms_api/admin.py
from django.contrib import admin

from sms_api.models import SmsLog


@admin.register(SmsLog)
class SmsLogAdmin(admin.ModelAdmin):
    """Read-only: logs are written by the send task, never by hand."""

    list_display = (
        "id",
        "sms_type",
        "recipient",
        "status",
        "provider",
        "provider_status",
        "sent_at",
        "created_at",
    )
    list_filter = ("sms_type", "status", "provider", "created_at")
    search_fields = ("recipient", "provider_message_id")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
