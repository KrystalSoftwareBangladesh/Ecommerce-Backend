# product_question_api/serializers/product_question.py
from rest_framework import serializers

from product_api.models import Product
from user_api.models import User
from user_api.serializers import UserSummarySerializer

from product_question_api.models import (
    ProductQuestion,
    ProductQuestionStatus,
)


QUESTION_MAX_LENGTH = 1000
ANSWER_MAX_LENGTH = 5000


class ProductQuestionProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ["id", "name", "slug"]


class ProductQuestionStaffSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = ["id", "full_name"]


class ProductQuestionPublicSerializer(serializers.ModelSerializer):
    """
    What the storefront shows. Never carries the asker's account or
    contact details; `status` is only ever `PUBLISHED`, or `PENDING`
    for the signed-in asker's own question.
    """

    class Meta:
        model = ProductQuestion
        fields = [
            "id", "question", "answer", "asker_name", "source", "status",
            "created_at", "answered_at",
        ]
        read_only_fields = fields


class ProductQuestionAskSerializer(serializers.Serializer):
    """
    Input for asking. `name` and one of `email`/`phone` are required
    for a guest; a signed-in user's request ignores them.
    """

    question = serializers.CharField(max_length=QUESTION_MAX_LENGTH)
    name = serializers.CharField(
        max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(
        max_length=30, required=False, allow_blank=True)

    def validate_question(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter your question.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            return attrs

        errors = {}
        if not (attrs.get("name") or "").strip():
            errors["name"] = ["Enter your name."]
        if not (attrs.get("email") or "").strip() and not (
            attrs.get("phone") or ""
        ).strip():
            errors["contact"] = [
                "Enter an email address or a phone number."
            ]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class ProductQuestionAdminSerializer(serializers.ModelSerializer):
    """Admin list and detail: everything, including contact details."""

    product = ProductQuestionProductSerializer(read_only=True)
    asked_by = UserSummarySerializer(read_only=True)
    answered_by = ProductQuestionStaffSerializer(read_only=True)

    class Meta:
        model = ProductQuestion
        fields = [
            "id", "product", "question", "answer", "status", "source",
            "display_order", "asker_name", "asked_by", "contact_email",
            "contact_phone", "answered_by", "answered_at", "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ProductQuestionStaffCreateSerializer(serializers.Serializer):
    """A staff FAQ: question and answer together, published at once."""

    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(is_active=True))
    question = serializers.CharField(max_length=QUESTION_MAX_LENGTH)
    answer = serializers.CharField(max_length=ANSWER_MAX_LENGTH)
    display_order = serializers.IntegerField(min_value=0, default=0)

    def validate_question(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the question.")
        return value

    def validate_answer(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the answer.")
        return value


class ProductQuestionUpdateSerializer(serializers.ModelSerializer):
    """
    Edit wording and order. Status changes go through the answer,
    publish and hide actions only.
    """

    question = serializers.CharField(
        max_length=QUESTION_MAX_LENGTH, required=False)
    answer = serializers.CharField(
        max_length=ANSWER_MAX_LENGTH, required=False, allow_blank=True)
    display_order = serializers.IntegerField(min_value=0, required=False)

    class Meta:
        model = ProductQuestion
        fields = ["question", "answer", "display_order"]

    def validate_question(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the question.")
        return value

    def validate(self, attrs):
        answer = attrs.get("answer")
        if (
            answer is not None
            and not answer.strip()
            and self.instance is not None
            and self.instance.status == ProductQuestionStatus.PUBLISHED
        ):
            raise serializers.ValidationError({
                "answer": [
                    "A published question needs an answer. Hide it "
                    "first to clear the answer."
                ]
            })
        if answer is not None:
            attrs["answer"] = answer.strip()
        return attrs


class ProductQuestionAnswerSerializer(serializers.Serializer):
    answer = serializers.CharField(max_length=ANSWER_MAX_LENGTH)

    def validate_answer(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter the answer.")
        return value
