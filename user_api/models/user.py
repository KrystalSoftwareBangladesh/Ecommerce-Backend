# user_api/models/user.py
from django.db import models
from django.utils.translation import gettext_lazy as _
from django.db.models.functions import Lower
from django.contrib.auth.models import AbstractUser, BaseUserManager  # noqa

from user_api.validators import validate_user_phone


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('The Email field must be set')
        email = self.normalize_email(email)
        username = extra_fields.get("username")
        if username:
            extra_fields["username"] = username.lower()

        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')

        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    ROLE_CHOICES = [
        ("OWNER", "Owner"),
        ("STAFF", "Staff"),
        ("CUSTOMER", "Customer"),
    ]
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default="CUSTOMER",
    )
    first_name = models.CharField(max_length=255, blank=True, null=True)
    middle_name = models.CharField(max_length=255, blank=True, null=True)
    last_name = models.CharField(max_length=255, blank=True, null=True)
    email = models.EmailField(
        _("email address"),
        blank=True,
        null=True,
        # unique=True,
    )
    # One canonical form (see user_api/phone.py); null when not set.
    phone = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        validators=[validate_user_phone],
        error_messages={"unique": "A user with this phone number exists."},
    )
    username = models.CharField(
        max_length=150,
        unique=True,
        error_messages={"unique": "A user with that username already exists."},
    )
    legacy_id = models.BigIntegerField(
        unique=True,
        null=True,
        blank=True,
        db_index=True,
    )
    is_deleted = models.BooleanField(default=False)
    added_at = models.DateTimeField(_('Added Date Time'), auto_now_add=True,)
    updated_at = models.DateTimeField(_('Updated Date Time'), auto_now=True,)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        # Blank is "no phone": "" must never collide on the unique column.
        self.phone = (self.phone or "").strip() or None
        super().save(*args, **kwargs)

    @property
    def full_name(self) -> str:
        return " ".join(filter(None, [
            self.first_name, self.middle_name, self.last_name
        ]))

    class Meta:
        verbose_name = 'User'
        verbose_name_plural = 'Users'

        permissions = [
            ("change_user_email", "Can change user email"),
            ("change_user_username", "Can change user username"),
            ("change_user_password", "Can change user password"),
            ("assign_user_role", "Can assign user role"),
            ("remove_user_role", "Can remove user role"),
        ]
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="unique_user_email_ci",
            ),
        ]

    def __str__(self):
        return self.full_name
