# review_api/serialziers/review.py
from rest_framework import serializers

from product_api.models import Product
from review_api.models import Review
from review_api.services.review import (
    REVIEW_ALREADY_REVIEWED,
    REVIEW_NOT_PURCHASED,
    create_review,
    update_review,
)
from user_api.models import User
from user_api.serializers import UserSummarySerializer


class ReviewerSerializer(serializers.ModelSerializer):
    """
    Public representation of a review author.

    Review lists are readable anonymously, so the author is exposed by
    display name only, never by email or username.
    """

    class Meta:
        model = User
        fields = ["id", "full_name"]


class ReviewListSerializer(serializers.ModelSerializer):
    created_by = ReviewerSerializer(read_only=True)
    status_label = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    class Meta:
        model = Review
        fields = [
            "id",
            "rating",
            "title",
            "body",
            "status",
            "status_label",
            "is_verified_purchase",
            "created_at",
            "created_by",
        ]


class ReviewProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ["id", "name", "slug"]


class ReviewAdminListSerializer(ReviewListSerializer):
    """
    Moderation list and detail (`GET /api/v1/reviews/` and
    `GET /api/v1/reviews/{id}/`, behind `view_review`): adds
    the product, the reviewer's contact details and the approval record.
    """

    product = ReviewProductSerializer(read_only=True)
    created_by = UserSummarySerializer(read_only=True)
    approved_by = ReviewerSerializer(read_only=True)

    class Meta(ReviewListSerializer.Meta):
        fields = ReviewListSerializer.Meta.fields + [
            "product",
            "approved_at",
            "approved_by",
            "updated_at",
        ]


class ReviewDetailSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="created_by", read_only=True)

    class Meta:
        model = Review
        fields = "__all__"
        read_only_fields = [
            "status",
            "approved_at",
            "approved_by",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
            "is_active",
            "deleted_at",
        ]


class ReviewCreateUpdateSerializer(serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(is_active=True)
    )

    class Meta:
        model = Review
        fields = [
            "id",
            "product",
            "rating",
            "title",
            "body",
        ]
        read_only_fields = ["id"]

    def create(self, validated_data):
        return create_review(
            product=validated_data.pop("product"),
            user=self.context["request"].user,
            **validated_data,
        )

    def update(self, instance, validated_data):
        return update_review(
            review=instance,
            user=self.context["request"].user,
            **validated_data,
        )


class ProductReviewSummarySerializer(serializers.Serializer):
    average_rating = serializers.FloatField(allow_null=True)
    total_reviews = serializers.IntegerField()


class ReviewEligibilitySerializer(serializers.Serializer):
    can_review = serializers.BooleanField()
    reason = serializers.ChoiceField(
        choices=[REVIEW_NOT_PURCHASED, REVIEW_ALREADY_REVIEWED],
        allow_null=True,
    )
