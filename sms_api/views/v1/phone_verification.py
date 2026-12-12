# sms_api/views/v1/phone_verification.py
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import extend_schema

from rest_framework import mixins, viewsets

from EcommerceBackend.core.permission import ModelPermissionAccess

from sms_api.models import PhoneVerification
from sms_api.serializers import PhoneVerificationSerializer


@extend_schema(tags=["SMS"])
class PhoneVerificationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read-only phone verification history (issue #683). Needs the model
    permission `sms_api.view_phoneverification`. `?user=<id>` limits it to
    one user.
    """

    permission_classes = [ModelPermissionAccess]
    serializer_class = PhoneVerificationSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["user"]

    def get_queryset(self):
        return PhoneVerification.objects.order_by("-created_at", "-id")
