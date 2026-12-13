# user_api/views/v1/phone_verification.py
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from drf_spectacular.utils import extend_schema

from sms_api.services.phone_verification import (
    CODE_LENGTH,
    confirm_code,
    is_phone_verified,
    request_code,
)


class PhoneVerificationRequestThrottle(UserRateThrottle):
    scope = "phone_verification_request"
    rate = "5/m"


class PhoneVerificationConfirmThrottle(UserRateThrottle):
    scope = "phone_verification_confirm"
    rate = "10/m"


class PhoneVerificationConfirmSerializer(serializers.Serializer):
    code = serializers.RegexField(
        regex=rf"^\d{{{CODE_LENGTH}}}$",
        error_messages={
            "invalid": f"Enter the {CODE_LENGTH}-digit code.",
        },
    )


class PhoneVerificationMessageSerializer(serializers.Serializer):
    message = serializers.CharField()


class PhoneVerificationStatusSerializer(serializers.Serializer):
    phone = serializers.CharField(allow_null=True)
    phone_verified = serializers.BooleanField()


class PhoneVerificationRequestView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [PhoneVerificationRequestThrottle]

    @extend_schema(
        tags=["Authentication"],
        operation_id="requestPhoneVerification",
        request=None,
        responses={200: PhoneVerificationMessageSerializer},
    )
    def post(self, request):
        request_code(request.user)
        return Response(
            {"message": "Verification code sent."},
            status=status.HTTP_200_OK,
        )


class PhoneVerificationConfirmView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [PhoneVerificationConfirmThrottle]

    @extend_schema(
        tags=["Authentication"],
        operation_id="confirmPhoneVerification",
        request=PhoneVerificationConfirmSerializer,
        responses={200: PhoneVerificationMessageSerializer},
    )
    def post(self, request):
        serializer = PhoneVerificationConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        confirm_code(request.user, serializer.validated_data["code"])
        return Response(
            {"message": "Phone number verified successfully."},
            status=status.HTTP_200_OK,
        )


class PhoneVerificationStatusView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = []

    @extend_schema(
        tags=["Authentication"],
        operation_id="phoneVerificationStatus",
        responses={200: PhoneVerificationStatusSerializer},
    )
    def get(self, request):
        return Response(
            {
                "phone": request.user.phone,
                "phone_verified": is_phone_verified(request.user),
            },
            status=status.HTTP_200_OK,
        )
