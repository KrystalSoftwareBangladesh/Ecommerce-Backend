# customer_api/models/customer.py
from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


class SmsMarketingChangedBy(models.TextChoices):
    CUSTOMER = "CUSTOMER", "Customer"
    STAFF = "STAFF", "Staff"


class CustomerProfile(models.Model):
    CUSTOMER_TYPE_CHOICES = [
        ("POS", "POS"),
        ("FACEBOOK", "Facebook"),
        ("WEBSITE", "Website")
    ]
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="customer_profile",
    )
    phone = models.CharField(max_length=30, blank=True, null=True)
    facebook_profile_url = models.URLField(blank=True, null=True)
    customer_type = models.CharField(
        max_length=20,
        choices=CUSTOMER_TYPE_CHOICES,
        default="POS",
    )
    notes = models.TextField(blank=True)
    # Promotional SMS (campaigns) only; never blocks transactional SMS such
    # as verification codes, welcome or order messages (issue #702).
    sms_marketing_opt_out = models.BooleanField(default=False)
    sms_marketing_changed_at = models.DateTimeField(null=True, blank=True)
    sms_marketing_changed_by = models.CharField(
        max_length=10,
        choices=SmsMarketingChangedBy.choices,
        blank=True,
        default="",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def account_phone(self):
        """
        The customer's phone: ``User.phone`` (the canonical one, issue #669)
        when set, else this profile's own ``phone`` until that field is
        migrated and removed. None when neither is set.
        """
        return self.user.phone or self.phone or None

    class Meta:
        indexes = [models.Index(fields=["phone"]),
                   models.Index(fields=["created_at"])]
        ordering = ["-created_at"]
        verbose_name = 'Customer Profile'
        permissions = [
            ("convert_customer_to_staff", "Can convert a customer to staff"),
            ("change_customer_phone", "Can change a customer's phone"),
        ]
        verbose_name_plural = 'Customer Profiles'

    def __str__(self):
        return f"{self.user.full_name or 'No name'} ({self.customer_type})"
