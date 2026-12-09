# product_question_api/models/product_question.py
from django.db import models

from EcommerceBackend.core.models import (
    TimeStampedModel, UserStampedModel, SoftDeleteModel,
)
from user_api.models import User


class ProductQuestionStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    PUBLISHED = 'PUBLISHED', 'Published'
    HIDDEN = 'HIDDEN', 'Hidden'


class ProductQuestionSource(models.TextChoices):
    CUSTOMER = 'CUSTOMER', 'Customer'
    STAFF = 'STAFF', 'Staff'


class ProductQuestion(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A question about one product, answered by staff.

    A customer question (signed in or guest) starts `PENDING` and is
    public only once staff answer it (`PUBLISHED`). A staff FAQ is
    created already answered and published. `contact_email` and
    `contact_phone` are what a guest typed; they are never public.
    """

    product = models.ForeignKey(
        'product_api.Product',
        on_delete=models.CASCADE,
        related_name='questions',
    )
    asked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='product_questions',
    )
    asker_name = models.CharField(max_length=150, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    question = models.TextField()
    answer = models.TextField(blank=True)
    answered_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='product_questions_answered',
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=ProductQuestionStatus.choices,
        default=ProductQuestionStatus.PENDING,
        db_index=True,
    )
    source = models.CharField(
        max_length=20,
        choices=ProductQuestionSource.choices,
        default=ProductQuestionSource.CUSTOMER,
    )
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['display_order', '-created_at', 'id']
        verbose_name = 'Product Question'
        verbose_name_plural = 'Product Questions'
        indexes = [
            models.Index(fields=['product', 'status', 'is_active']),
        ]

    def __str__(self):
        return f"{self.question[:50]} ({self.product_id})"
