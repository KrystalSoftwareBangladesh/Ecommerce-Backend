# product_question_api/admin.py
from django.contrib import admin

from .models import ProductQuestion


@admin.register(ProductQuestion)
class ProductQuestionAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'question_short', 'product', 'status', 'source',
        'asker_name', 'created_at', 'answered_at', 'is_active',
    )
    list_display_links = ('id', 'question_short')
    list_filter = ('status', 'source', 'is_active', 'created_at')
    search_fields = (
        'question', 'answer', 'asker_name', 'contact_email',
        'contact_phone', 'product__name',
    )
    list_select_related = ('product', 'asked_by', 'answered_by')
    raw_id_fields = ('product', 'asked_by', 'answered_by')
    readonly_fields = (
        'created_by', 'updated_by', 'created_at', 'updated_at',
        'answered_at', 'deleted_at',
    )
    ordering = ('-created_at',)
    list_per_page = 25

    @admin.display(description='Question', ordering='question')
    def question_short(self, obj):
        if len(obj.question) > 60:
            return f"{obj.question[:57]}..."
        return obj.question
