# user_api/views/v1/user.py
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework import generics, permissions
from rest_framework import status
from rest_framework import viewsets

from django.db.models import Exists, OuterRef
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import extend_schema, OpenApiResponse

from EcommerceBackend.core.permission import ModelPermissionAccess

from sms_api.models import PhoneVerification
from user_api.filters import UserFilter
from user_api.models import User
from user_api.serializers import (
    UserProfileSerializer, AssignGroupSerializer, RemoveGroupSerializer,
    UserExistenceCheckSerializer, UserListSerializer, UserDetailSerializer,
    UserCreateSerializer, UserUpdateSerializer, ChangeUserPasswordSerializer,
    ChangeUserUsernameSerializer, ChangeUserEmailSerializer,
    UserSelfUpdateSerializer,
)


@extend_schema(tags=["Users"])
class UserProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        """
            Return the authenticated user with groups
            and permissions prefetched.
        """
        return User.objects.filter(
            pk=self.request.user.pk
        ).prefetch_related(
            'groups',
            'user_permissions',
            'groups__permissions',
        ).first()

    def get_serializer_class(self):
        if self.request and self.request.method in ("PUT", "PATCH"):
            return UserSelfUpdateSerializer
        return UserProfileSerializer

    @extend_schema(
        request=UserSelfUpdateSerializer,
        responses={200: UserProfileSerializer},
        description=(
            "Update your own name and username. Email and phone can be "
            "added only while the account has none (issue #696); once set "
            "they are ignored here. Role and groups are never changed from "
            "here."
        ),
    )
    def update(self, request, *args, **kwargs):
        # Always partial: a PUT missing a field leaves it as it is.
        serializer = self.get_serializer(
            self.get_object(), data=request.data, partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            UserProfileSerializer(
                self.get_object(), context=self.get_serializer_context(),
            ).data
        )

    def patch(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)


@extend_schema(tags=["Users"])
class UserViewSet(viewsets.ModelViewSet):
    serializer_class = UserProfileSerializer
    permission_classes = [
        ModelPermissionAccess,
    ]
    custom_permissions = {
        "assign_role": "assign_user_role",
        "remove_role": "remove_user_role",
        "change_password": "change_user_password",
        "change_username": "change_user_username",
        "change_email": "change_user_email",
    }
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = UserFilter
    search_fields = [
        'first_name',
        'middle_name',
        'last_name',
        'email',
        'username',
    ]

    def get_queryset(self):
        queryset = (
            User.objects
            .filter(
                is_deleted=False,
                role__in=["OWNER", "STAFF"],
            )
            .order_by("-added_at", "-id")
        )
        if not self.request.user.is_superuser:
            queryset = queryset.filter(is_superuser=False)

        if self.action in ["list", "retrieve"]:
            queryset = queryset.prefetch_related("groups").annotate(
                # One query for every row's "phone verified" badge.
                phone_verified=Exists(PhoneVerification.objects.filter(
                    user=OuterRef("pk"),
                    phone=OuterRef("phone"),
                    verified_at__isnull=False,
                )),
            )

        return queryset

    def get_serializer_class(self):
        if self.action == "list":
            return UserListSerializer
        if self.action == "retrieve":
            return UserDetailSerializer
        if self.action == "create":
            return UserCreateSerializer
        if self.action in ["update", "partial_update"]:
            return UserUpdateSerializer
        if self.action == "assign_role":
            return AssignGroupSerializer
        if self.action == "remove_role":
            return RemoveGroupSerializer
        if self.action == "change_password":
            return ChangeUserPasswordSerializer
        if self.action == "change_username":
            return ChangeUserUsernameSerializer
        if self.action == "change_email":
            return ChangeUserEmailSerializer

        return UserDetailSerializer

    def update(self, request, *args, **kwargs):
        user = self.get_object()

        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot edit your own user account."
            )

        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        user = self.get_object()

        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot edit your own user account."
            )

        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        user = self.get_object()
        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot delete your own user account."
            )

        user.delete()

        return Response(
            {
                "success": True,
                "message": "User deleted successfully.",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=AssignGroupSerializer,
        responses={
            200: OpenApiResponse(
                description="Role assigned successfully."
            ),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="assign-role",
    )
    def assign_role(self, request, *args, **kwargs):
        user = self.get_object()
        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot assign role to your own user account."
            )
        if user.is_superuser:
            raise PermissionDenied(
                "You cannot assign roles to a superuser."
            )

        serializer = AssignGroupSerializer(
            instance=user,
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "success": True,
                "message": "Role assigned successfully.",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=RemoveGroupSerializer,
        responses={
            200: OpenApiResponse(
                description="Role removed successfully."
            ),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="remove-role",
    )
    def remove_role(self, request, *args, **kwargs):
        user = self.get_object()
        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot remove role from your own user account."
            )
        if user.is_superuser:
            raise PermissionDenied(
                "You cannot remove roles from a superuser."
            )

        serializer = RemoveGroupSerializer(
            instance=user,
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "success": True,
                "message": "Role removed successfully.",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=ChangeUserPasswordSerializer,
        responses={
            200: OpenApiResponse(
                description="Password changed successfully."
            ),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="change-password",
    )
    def change_password(self, request, *args, **kwargs):
        user = self.get_object()

        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot change your own password."
            )

        serializer = ChangeUserPasswordSerializer(
            instance=user,
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "success": True,
                "message": "Password changed successfully.",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=ChangeUserUsernameSerializer,
        responses={
            200: OpenApiResponse(
                description="Username changed successfully."
            ),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="change-username",
    )
    def change_username(self, request, *args, **kwargs):
        user = self.get_object()

        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot change your own username."
            )

        serializer = ChangeUserUsernameSerializer(
            instance=user,
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "success": True,
                "message": "Username changed successfully.",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=ChangeUserEmailSerializer,
        responses={
            200: OpenApiResponse(
                description="Email changed successfully."
            ),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="change-email",
    )
    def change_email(self, request, *args, **kwargs):
        user = self.get_object()

        if user.pk == request.user.pk:
            raise PermissionDenied(
                "You cannot change your own email."
            )

        serializer = ChangeUserEmailSerializer(
            instance=user,
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                "success": True,
                "message": "Email changed successfully.",
            },
            status=status.HTTP_200_OK,
        )


@extend_schema(tags=["Users"])
class UserExistenceCheckView(APIView):
    """
    POST /user/v1/verify/
    Check if a user exists by email or username.
    """
    serializer_class = UserExistenceCheckSerializer

    @extend_schema(
        request=UserExistenceCheckSerializer,
        responses={200: None},
        summary="Verify if a user exists by email or username",
        description="Accepts either an email or username and returns whether the user exists.", # noqa
    )
    def post(self, request):
        serializer = UserExistenceCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = None
        if data.get("email"):
            value = data["email"].strip().lower()
            user = User.objects.filter(email=value).first()
            field = "email"
        elif data.get("username"):
            user = User.objects.filter(username=data["username"]).first()
            field = "username"
            value = data["username"]

        if user:
            return Response(
                {"exists": True, "field": field, "value": value},
                status=status.HTTP_200_OK,
            )
        else:
            return Response(
                {"exists": False},
                status=status.HTTP_200_OK,
            )
