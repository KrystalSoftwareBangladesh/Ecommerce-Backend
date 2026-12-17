# email_api/admin.py
from django.contrib import admin

from email_api.models import (
    EmailCampaign,
    EmailCampaignRecipient,
    EmailContact,
    EmailContactList,
    EmailDoNotMessage,
    EmailLog,
    EmailTemplate,
    EmailVerification,
    OrderNotificationRecipient,
)


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "email_type",
        "recipient",
        "subject",
        "status",
        "provider",
        "sent_at",
        "created_at",
    )
    list_filter = (
        "email_type",
        "status",
        "provider",
        "created_at",
    )
    search_fields = (
        "recipient",
        "subject",
        "provider_message_id",
        "idempotency_key",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "sent_at",
        "provider_message_id",
    )
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    list_per_page = 50


@admin.register(EmailVerification)
class EmailVerificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "token_hash",
        "expires_at",
        "verified_at",
        "created_at",
    )
    list_filter = (
        "verified_at",
        "expires_at",
        "created_at",
    )
    search_fields = (
        "user__email",
        "user__username",
        "token_hash",
    )
    readonly_fields = (
        "user",
        "token_hash",
        "expires_at",
        "verified_at",
        "created_at",
        "updated_at",
    )
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    list_per_page = 50


@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "subject", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name", "subject", "body")
    readonly_fields = ("created_by", "updated_by", "deleted_at")


@admin.register(EmailDoNotMessage)
class EmailDoNotMessageAdmin(admin.ModelAdmin):
    list_display = ("id", "email", "note", "created_by", "created_at")
    search_fields = ("email", "note")
    readonly_fields = ("created_by",)


@admin.register(EmailContactList)
class EmailContactListAdmin(admin.ModelAdmin):
    """Read-only: lists are imported through the API."""

    list_display = ("id", "name", "source", "is_active", "created_by",
                    "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "source")
    readonly_fields = [f.name for f in EmailContactList._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmailContact)
class EmailContactAdmin(admin.ModelAdmin):
    list_display = ("id", "email", "name", "contact_list")
    search_fields = ("email", "name")
    readonly_fields = [f.name for f in EmailContact._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class EmailCampaignRecipientInline(admin.TabularInline):
    model = EmailCampaignRecipient
    extra = 0
    can_delete = False
    show_change_link = False
    fields = ("email", "status", "skip_reason", "email_log",
              "dispatched_at")
    readonly_fields = fields
    max_num = 0

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(EmailCampaign)
class EmailCampaignAdmin(admin.ModelAdmin):
    """Read-only: campaigns are run through the API (send, cancel)."""

    list_display = (
        "id", "name", "status", "audience_type", "total_recipients",
        "scheduled_at", "started_at", "finished_at",
    )
    list_filter = ("status", "audience_type")
    search_fields = ("name",)
    readonly_fields = [
        field.name for field in EmailCampaign._meta.fields
    ]
    exclude = ("customers",)
    inlines = [EmailCampaignRecipientInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OrderNotificationRecipient)
class OrderNotificationRecipientAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "email",
        "name",
        "is_active",
        "deleted_at",
        "created_at",
    )
    list_filter = (
        "is_active",
        "created_at",
    )
    search_fields = (
        "email",
        "name",
    )
    readonly_fields = (
        "created_by",
        "updated_by",
        "created_at",
        "updated_at",
        "deleted_at",
    )
    ordering = ("email",)
