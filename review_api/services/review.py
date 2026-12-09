# review_api/services/review.py
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import exceptions

from EcommerceBackend.core.choices import ModerationStatus
from review_api.models import Review
from sale_api.models import Sale, SaleStatus


REVIEW_NOT_PURCHASED = "NOT_PURCHASED"
REVIEW_ALREADY_REVIEWED = "ALREADY_REVIEWED"

NOT_PURCHASED_MESSAGE = (
    "Only customers who have ordered this product can review it."
)

# Orders in these statuses do not entitle the customer to review.
NON_QUALIFYING_SALE_STATUSES = [
    SaleStatus.CANCELLED,
    SaleStatus.RETURNED,
]


def has_ordered_product(*, user, product):
    """
    True if the user has an active order, from any channel, that
    contains a variant of the product and is neither cancelled nor
    returned.
    """

    if not user or not user.is_authenticated:
        return False

    return Sale.objects.filter(
        customer__user=user,
        is_active=True,
        items__product_variant__product=product,
    ).exclude(
        status__in=NON_QUALIFYING_SALE_STATUSES,
    ).exists()


def has_reviewed_product(*, user, product):
    """
    True if the user already has a review of the product that was not
    rejected. Mirrors the one-review-per-user-per-product constraint.
    """

    return Review.objects.filter(
        product=product,
        created_by=user,
    ).exclude(
        status=ModerationStatus.REJECTED,
    ).exists()


def get_review_eligibility(*, user, product):
    """
    Whether the user may review the product, and the reason if not.
    """

    if has_reviewed_product(user=user, product=product):
        return {"can_review": False, "reason": REVIEW_ALREADY_REVIEWED}

    if not has_ordered_product(user=user, product=product):
        return {"can_review": False, "reason": REVIEW_NOT_PURCHASED}

    return {"can_review": True, "reason": None}


def create_review(
    *,
    product,
    user,
    rating,
    title,
    body,
):
    """
    Create a new product review.

    Business Rules
    --------------
    - One active review per user per product.
    - Only a user who has ordered the product may review it (any
      channel; cancelled and returned orders do not count). Such a
      review is a verified purchase.
    - Newly created reviews are always Pending.
    """

    if product is None:
        raise ValidationError("Product is required.")

    # existing_review = Review.objects.filter(
    #     product=product,
    #     created_by=user,
    #     is_active=True,
    # ).exists()
    existing_review = Review.objects.filter(
        product=product,
        created_by=user,
    ).exclude(
        status=ModerationStatus.REJECTED,
    ).exists()

    if existing_review:
        raise ValidationError(
            "You have already reviewed this product."
        )

    if not has_ordered_product(user=user, product=product):
        raise exceptions.ValidationError({"detail": NOT_PURCHASED_MESSAGE})

    with transaction.atomic():
        review = Review.objects.create(
            product=product,
            rating=rating,
            title=title,
            body=body,
            is_verified_purchase=True,
            created_by=user,
            updated_by=user,
            status=ModerationStatus.PENDING,
        )

    return review


def update_review(
    *,
    review,
    user,
    **validated_data,
):
    """
    Update a review.

    Business Rules
    --------------
    - Only owner can update.
    - Any edit sends the review back to Pending.
    """

    if review.created_by_id != user.id:
        raise ValidationError(
            "You do not have permission to edit this review."
        )

    with transaction.atomic():
        for field, value in validated_data.items():
            setattr(review, field, value)

        review.updated_by = user

        review.reset_to_pending()

        review.save()

    return review


def delete_review(
    *,
    review,
    user,
):
    """
    Soft delete a review.
    """

    if review.created_by_id != user.id:
        raise ValidationError(
            "You do not have permission to delete this review."
        )

    review.updated_by = user
    review.save(update_fields=["updated_by", "updated_at"])

    review.soft_delete()

    return review


def approve_review(
    *,
    review,
    user,
):
    """
    Approve a review.

    A rejected review cannot be approved while its author has another
    non-rejected review of the same product: one review per user per
    product.
    """

    if review.status == ModerationStatus.REJECTED and Review.objects.filter(
        product_id=review.product_id,
        created_by_id=review.created_by_id,
    ).exclude(
        status=ModerationStatus.REJECTED,
    ).exclude(pk=review.pk).exists():
        raise exceptions.ValidationError({
            "detail": (
                "This customer already has another review of this "
                "product. Reject that review first."
            ),
        })

    review.approve(user)

    return review


def reject_review(
    *,
    review,
):
    """
    Reject a review.
    """

    review.reject()

    return review
