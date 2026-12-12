# user_api/serializers/user.py
from rest_framework import serializers

from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password

from drf_spectacular.utils import extend_schema_field

from email_api.models import EmailVerification
from user_api.models import User
from user_api.phone import PhoneVerifiedMixin, UserPhoneValidationMixin
from .group import GroupSummarySerializer


class GroupPKRelatedField(serializers.PrimaryKeyRelatedField):
    def to_representation(self, value):
        return {
            'id': value.id,
            'name': value.name,
        }


class UserSelfUpdateSerializer(serializers.ModelSerializer):
    """
    What a signed-in user may change about their own account through
    `PATCH /api/v1/users/me/` (issue #694): the name and the username only.
    Email and phone are changed by staff, and role, groups and permissions
    never from here. Any other field sent is ignored.
    """

    class Meta:
        model = User
        fields = ['first_name', 'middle_name', 'last_name', 'username']


class UserProfileSerializer(UserPhoneValidationMixin, PhoneVerifiedMixin,
                            serializers.ModelSerializer):
    email_verified = serializers.SerializerMethodField()
    phone_verified = serializers.SerializerMethodField()
    password = serializers.CharField(
        write_only=True,
        # required=True,
        required=False,
        validators=[validate_password],
    )
    confirm_password = serializers.CharField(
        write_only=True,
        # required=True,
        required=False,
    )

    groups = GroupPKRelatedField(
        queryset=Group.objects.all(),
        many=True,
        required=False,
    )
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'full_name', 'first_name', 'middle_name', 'last_name',
            'email', 'phone', 'username', 'password', 'confirm_password',
            'groups',
            'permissions', 'is_superuser', 'role', 'email_verified',
            'phone_verified',
        ]
        read_only_fields = ['id', 'is_superuser']
        write_only = ['password', 'confirm_password']

    def __init__(self, *args, **kwargs):
        """Dynamically modify fields based on request method."""
        super().__init__(*args, **kwargs)
        request = self.context.get('request')   # noqa

    def to_representation(self, instance):
        """
            Modify response to always return full_name instead of separate
            name fields. Also rename is_superuser to is_superadmin.
        """
        data = super().to_representation(instance)

        data.pop('first_name', None)
        data.pop('middle_name', None)
        data.pop('last_name', None)

        # Rename is_superuser to is_superadmin
        if 'is_superuser' in data:
            data['is_superadmin'] = data.pop('is_superuser')

        return data

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_permissions(self, obj) -> list[str]:
        return sorted(obj.get_all_permissions())

    @extend_schema_field(serializers.BooleanField())
    def get_email_verified(self, obj):
        if not obj.email:
            return False

        return EmailVerification.objects.filter(
            user=obj,
            verified_at__isnull=False,
        ).exists()

    def validate(self, data):
        return data

    def _create_validation(self, data):
        if not data.get('username', None):
            raise serializers.ValidationError({"username": "Username required"})    # noqa

        if not data.get('email', None):
            raise serializers.ValidationError({"email": "Email required"})

        password = data.get('password', None)
        confirm_password = data.get('confirm_password', None)

        # if not password or not confirm_password:
        #     raise serializers.ValidationError({
        #         "password": "Password and Confirm Password both required",
        #     })

        if password != confirm_password:
            raise serializers.ValidationError({
                "password": "Password do not match"
            })

    def create(self, validated_data):
        """
            Create a new user and assign a role.
        """
        self._create_validation(data=validated_data)

        validated_data.pop('confirm_password', None)
        groups = validated_data.pop('groups', [])

        password = validated_data.pop('password', None)
        # user = User.objects.create_user(**validated_data)
        user = User(**validated_data)

        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()

        user.save()
        user.groups.set(groups)

        return user

    def update(self, instance, validated_data):
        validated_data.pop('password', None)
        validated_data.pop('confirm_password', None)
        groups = validated_data.pop('groups', None)

        user = super().update(instance, validated_data)
        if groups is not None:
            user.groups.set(groups)
        return user


class UserCreateSerializer(UserPhoneValidationMixin,
                           serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
    )

    confirm_password = serializers.CharField(
        write_only=True,
        required=True,
    )

    class Meta:
        model = User
        fields = [
            "id",
            "full_name",
            "first_name",
            "middle_name",
            "last_name",
            "email",
            "phone",
            "username",
            "password",
            "confirm_password",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        password = attrs.get("password")
        confirm_password = attrs.get("confirm_password")

        if password != confirm_password:
            raise serializers.ValidationError({
                "password": "Password do not match."
            })

        return attrs

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError(
                "A user with this email already exists."
            )
        return value

    def create(self, validated_data):
        validated_data.pop("confirm_password")
        password = validated_data.pop("password")
        # user = User(**validated_data, role="STAFF",)
        # user.set_password(password)
        # user.save()

        # return user
        return User.objects.create_user(
            email=validated_data.pop("email"),
            password=password,
            role="STAFF",
            **validated_data,
        )


class UserUpdateSerializer(UserPhoneValidationMixin,
                           serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id",
            "full_name",
            "first_name",
            "middle_name",
            "last_name",
            "email",
            "phone",
            "username",
        ]
        read_only_fields = ["id"]

    def validate_email(self, value):
        value = value.strip().lower()

        if User.objects.filter(email=value).exclude(
            pk=self.instance.pk
        ).exists():
            raise serializers.ValidationError(
                "A user with this email already exists."
            )

        return value


class UserListSerializer(PhoneVerifiedMixin, serializers.ModelSerializer):
    phone_verified = serializers.SerializerMethodField()
    groups = GroupSummarySerializer(
        many=True,
        read_only=True,
    )

    class Meta:
        model = User
        fields = [
            "id",
            "full_name",
            "email",
            "phone",
            "phone_verified",
            "username",
            "groups",
        ]


class UserDetailSerializer(PhoneVerifiedMixin, serializers.ModelSerializer):
    phone_verified = serializers.SerializerMethodField()
    groups = GroupSummarySerializer(
        many=True,
        read_only=True,
    )

    class Meta:
        model = User
        fields = [
            "id",
            "full_name",
            "first_name",
            "middle_name",
            "last_name",
            "email",
            "phone",
            "phone_verified",
            "username",
            "groups",
            "is_superuser",
        ]
        read_only_fields = [
            "id",
            "is_superuser",
        ]

    @extend_schema_field(
        serializers.ListField(
            child=serializers.CharField()
        )
    )
    def get_permissions(self, obj) -> list[str]:
        return sorted(obj.get_all_permissions())

    def to_representation(self, instance):
        data = super().to_representation(instance)

        data.pop("first_name", None)
        data.pop("middle_name", None)
        data.pop("last_name", None)

        data["is_superadmin"] = data.pop("is_superuser")

        return data


class ChangeUserUsernameSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["username"]

    def validate_username(self, value):
        value = value.strip().lower()

        if User.objects.filter(
            username__iexact=value
        ).exclude(
            pk=self.instance.pk
        ).exists():
            raise serializers.ValidationError(
                "A user with this username already exists."
            )

        return value

    def update(self, instance, validated_data):
        instance.username = validated_data["username"]
        instance.save(update_fields=["username", "updated_at"])

        return instance


class ChangeUserEmailSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["email"]

    def validate_email(self, value):
        value = value.strip().lower()

        if User.objects.filter(
            email=value
        ).exclude(
            pk=self.instance.pk
        ).exists():
            raise serializers.ValidationError(
                "A user with this email already exists."
            )

        return value

    def update(self, instance, validated_data):
        instance.email = validated_data["email"]
        instance.save(update_fields=["email", "updated_at"])

        return instance


class UserExistenceCheckSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)

    def validate(self, data):
        if not data.get("email") and not data.get("username"):
            raise serializers.ValidationError(
                "Either email or username must be provided."
            )
        return data


class UserSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'full_name', 'email', 'username']
