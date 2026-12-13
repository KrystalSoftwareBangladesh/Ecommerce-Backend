# sms_api/admin.py
from django.contrib import admin

from sms_api.models import (
    PhoneVerification,
    SmsCampaign,
    SmsCampaignRecipient,
    SmsLog,
    SmsTemplate,
)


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


@admin.register(PhoneVerification)
class PhoneVerificationAdmin(admin.ModelAdmin):
    """
    Read-only phone verification history (issue #683). The code hash is
    never shown.
    """

    list_display = (
        "id",
        "user",
        "phone",
        "attempts",
        "is_verified",
        "expires_at",
        "verified_at",
        "created_at",
    )
    list_filter = ("created_at",)
    search_fields = ("phone", "user__email", "user__username")
    exclude = ("code_hash",)
    ordering = ("-created_at",)

    @admin.display(boolean=True, description="Verified")
    def is_verified(self, obj):
        return obj.verified_at is not None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SmsTemplate)
class SmsTemplateAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name", "body")
    readonly_fields = ("created_by", "updated_by", "deleted_at")


class SmsCampaignRecipientInline(admin.TabularInline):
    model = SmsCampaignRecipient
    extra = 0
    can_delete = False
    show_change_link = False
    fields = ("phone", "status", "skip_reason", "sms_log", "dispatched_at")
    readonly_fields = fields
    max_num = 0

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SmsCampaign)
class SmsCampaignAdmin(admin.ModelAdmin):
    """Read-only: campaigns are run through the API (send, cancel)."""

    list_display = (
        "id", "name", "status", "audience_type", "total_recipients",
        "scheduled_at", "started_at", "finished_at",
    )
    list_filter = ("status", "audience_type")
    search_fields = ("name",)
    readonly_fields = [
        field.name for field in SmsCampaign._meta.fields
    ]
    exclude = ("customers",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
