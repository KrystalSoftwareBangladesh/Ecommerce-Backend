# email_api/views/v1/unsubscribe.py
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, serializers, views
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from email_api.services import unsubscribe as unsubscribe_service


class EmailUnsubscribeResponseSerializer(serializers.Serializer):
    email = serializers.EmailField()
    unsubscribed = serializers.BooleanField(required=False)


@extend_schema(tags=["Email"])
class EmailUnsubscribeView(views.APIView):
    """
    Public, unauthenticated (like the email-verification confirm view):
    a campaign email's unsubscribe link, and the one-click endpoint a
    mail client POSTs to directly (RFC 8058). The token is a signed,
    time-limited value naming the address; no login is involved.
    """

    permission_classes = [permissions.AllowAny]

    def _token(self, request):
        return (
            request.query_params.get("token")
            or request.data.get("token")
            or ""
        ).strip()

    @extend_schema(
        responses={200: EmailUnsubscribeResponseSerializer},
        description=(
            "The address a token names, for a confirmation page to show "
            "before the user confirms. Changes nothing."
        ),
    )
    def get(self, request):
        email = unsubscribe_service.verify_token(self._token(request))
        if not email:
            raise ValidationError(
                {"token": ["This link has expired or is invalid."]})
        return Response({"email": email})

    @extend_schema(
        request=None,
        responses={200: EmailUnsubscribeResponseSerializer},
        description=(
            "Unsubscribe the token's address: the shared opt-out flag "
            "for a matching customer account, or a do-not-email entry "
            "otherwise. A mail client may POST here directly "
            "(List-Unsubscribe-Post: List-Unsubscribe=One-Click), with "
            "no body but the token in the query string."
        ),
    )
    def post(self, request):
        email = unsubscribe_service.verify_token(self._token(request))
        if not email:
            raise ValidationError(
                {"token": ["This link has expired or is invalid."]})
        unsubscribe_service.unsubscribe(email)
        return Response({"email": email, "unsubscribed": True})
