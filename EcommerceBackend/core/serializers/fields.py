# EcommerceBackend/core/serializers/fields.py
from rest_framework import serializers

from EcommerceBackend.core.phone import (
    INVALID_PHONE_MESSAGE,
    is_valid_phone,
    normalize_phone,
)


class AbsoluteImageField(serializers.ImageField):

    def to_representation(self, value):
        url = super().to_representation(value)

        if not url:
            return None

        if url.startswith(("http://", "https://")):
            return url

        request = self.context.get("request")

        if request:
            return request.build_absolute_uri(url)

        return url


class AbsoluteFileField(serializers.FileField):
    """Same absolute-URL behaviour as ``AbsoluteImageField``, for a
    non-image file (e.g. ``wagtaildocs.Document.file``)."""

    def to_representation(self, value):
        url = super().to_representation(value)

        if not url:
            return None

        if url.startswith(("http://", "https://")):
            return url

        request = self.context.get("request")

        if request:
            return request.build_absolute_uri(url)

        return url


class LowercaseSlugField(serializers.SlugField):
    """``SlugField`` that lowercases its input before validation.

    Slugs are matched case-sensitively in URLs and uniqueness checks, so
    ``Processor`` and ``processor`` would otherwise be two different
    slugs. Lowercasing in ``to_internal_value`` runs before the field's
    validators (slug pattern, ``UniqueValidator``), so they see the value
    that will be stored.
    """

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = data.lower()
        return super().to_internal_value(data)


class PhoneField(serializers.CharField):
    """``CharField`` for a phone number (``EcommerceBackend/core/phone.py``).

    Returns the normalised form (separators removed, optional leading
    ``+``) and rejects anything that is not 7-15 digits. A value that is
    blank once normalised is refused like any blank value, unless the
    field is declared with ``allow_blank=True``, in which case it is "".
    """

    default_error_messages = {
        "blank": "A phone number is required.",
        "invalid_phone": INVALID_PHONE_MESSAGE,
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 30)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        phone = normalize_phone(super().to_internal_value(data))
        if not phone:
            if self.allow_blank:
                return ""
            self.fail("blank")
        if not is_valid_phone(phone):
            self.fail("invalid_phone")
        return phone
