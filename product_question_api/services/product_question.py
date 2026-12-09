# product_question_api/services/product_question.py
import re
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from rest_framework import exceptions

from customer_api.models import CustomerProfile
from user_api.models import User

from product_question_api.models import (
    ProductQuestion,
    ProductQuestionSource,
    ProductQuestionStatus,
)


PHONE_SEPARATORS = re.compile(r"[\s\-().]")
PHONE_PATTERN = re.compile(r"^\+?\d{7,15}$")
INVALID_PHONE_MESSAGE = (
    "Enter a valid phone number: 7 to 15 digits, optionally starting "
    "with +."
)
CONTACT_REQUIRED_MESSAGE = "Enter an email address or a phone number."
ANSWER_REQUIRED_MESSAGE = "Answer the question before publishing it."


def normalize_phone(value):
    """
    Return the phone in its one stored form: separators removed and an
    optional leading `+` kept. Raise `ValidationError` when the result
    is not 7-15 digits. A blank value returns "".
    """
    phone = PHONE_SEPARATORS.sub("", (value or "").strip())
    if not phone:
        return ""
    if not PHONE_PATTERN.match(phone):
        raise exceptions.ValidationError({"phone": [INVALID_PHONE_MESSAGE]})
    return phone


def _create_guest_user(*, name, email, phone):
    username = email or str(uuid.uuid4())
    if User.objects.filter(username__iexact=username).exists():
        username = str(uuid.uuid4())

    user = User(
        username=username,
        email=email or None,
        first_name=name,
        role="CUSTOMER",
    )
    # No password: a guest account cannot sign in until its owner sets
    # one through "forgot password" (which proves the email is theirs).
    user.set_unusable_password()
    user.save()

    CustomerProfile.objects.create(
        user=user,
        phone=phone or None,
        customer_type="WEBSITE",
    )
    return user


def resolve_guest_user(*, name, email="", phone=""):
    """
    Find or create the user a guest question belongs to.

    The email decides first, then the phone on a customer profile; with
    no match a password-less CUSTOMER user is created. An existing
    account is never changed, so asking with someone's contact details
    reveals and alters nothing about their account.
    """
    if email:
        user = User.objects.filter(email__iexact=email).first()
        if user:
            return user

    if phone:
        profile = (
            CustomerProfile.objects.filter(phone=phone)
            .select_related("user")
            .order_by("created_at", "id")
            .first()
        )
        if profile:
            return profile.user

    try:
        with transaction.atomic():
            return _create_guest_user(name=name, email=email, phone=phone)
    except IntegrityError:
        # A concurrent request created the account for this email first.
        user = None
        if email:
            user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise
        return user


@transaction.atomic
def ask_question(*, product, question, user=None, name="", email="",
                 phone=""):
    """
    Record a customer question. A signed-in user asks as themselves;
    a guest gives a name and an email or a phone (at least one).
    """
    email = (email or "").strip().lower()
    phone = normalize_phone(phone)
    name = (name or "").strip()

    is_guest = user is None or not user.is_authenticated
    if not is_guest:
        asked_by = user
        asker_name = user.full_name or name
        # The account already holds the contact details.
        email, phone = "", ""
    else:
        if not email and not phone:
            raise exceptions.ValidationError(
                {"detail": CONTACT_REQUIRED_MESSAGE}
            )
        asked_by = resolve_guest_user(name=name, email=email, phone=phone)
        asker_name = name

    return ProductQuestion.objects.create(
        product=product,
        asked_by=asked_by,
        asker_name=asker_name,
        contact_email=email,
        contact_phone=phone,
        question=question.strip(),
        status=ProductQuestionStatus.PENDING,
        source=ProductQuestionSource.CUSTOMER,
        created_by=asked_by,
        updated_by=asked_by,
    )


@transaction.atomic
def create_staff_question(*, product, question, answer, user,
                          display_order=0):
    """A staff FAQ: created answered and published."""
    now = timezone.now()
    return ProductQuestion.objects.create(
        product=product,
        question=question.strip(),
        answer=answer.strip(),
        answered_by=user,
        answered_at=now,
        status=ProductQuestionStatus.PUBLISHED,
        source=ProductQuestionSource.STAFF,
        display_order=display_order,
        created_by=user,
        updated_by=user,
    )


@transaction.atomic
def answer_question(*, product_question, answer, user):
    """Save the answer and publish the question."""
    product_question.answer = answer.strip()
    product_question.answered_by = user
    product_question.answered_at = timezone.now()
    product_question.status = ProductQuestionStatus.PUBLISHED
    product_question.updated_by = user
    product_question.save(update_fields=[
        "answer", "answered_by", "answered_at", "status", "updated_by",
        "updated_at",
    ])
    return product_question


@transaction.atomic
def publish_question(*, product_question, user):
    if not product_question.answer.strip():
        raise exceptions.ValidationError({"detail": ANSWER_REQUIRED_MESSAGE})
    product_question.status = ProductQuestionStatus.PUBLISHED
    product_question.updated_by = user
    product_question.save(update_fields=["status", "updated_by", "updated_at"])
    return product_question


@transaction.atomic
def hide_question(*, product_question, user):
    product_question.status = ProductQuestionStatus.HIDDEN
    product_question.updated_by = user
    product_question.save(update_fields=["status", "updated_by", "updated_at"])
    return product_question


def get_storefront_questions(*, product, user=None):
    """
    Published questions of a product, plus, for a signed-in user, their
    own questions still waiting for an answer.
    """
    visible = Q(status=ProductQuestionStatus.PUBLISHED)
    if user is not None and user.is_authenticated:
        visible |= Q(status=ProductQuestionStatus.PENDING, asked_by=user)

    return ProductQuestion.objects.filter(
        visible,
        product=product,
        is_active=True,
    ).order_by("display_order", "-created_at", "id")
