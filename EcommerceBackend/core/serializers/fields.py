# EcommerceBackend/core/serializers/fields.py
from rest_framework import serializers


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
