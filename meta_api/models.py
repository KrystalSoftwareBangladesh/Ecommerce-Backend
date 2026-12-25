# meta_api/models.py
"""Store-level metadata.

``CompanySettings`` holds the seller's own details (name, contact,
tax id, logo) that documents and emails print. Exactly one row can
exist: ``save()`` always writes to ``SINGLETON_PK`` and the
``CheckConstraint`` is the database-level backstop. Read it through
``get_solo()``, or through ``meta_api.services.get_company_profile``
which also applies the env fallbacks.
"""
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel, UserStampedModel


class CompanySettings(TimeStampedModel, UserStampedModel):
    SINGLETON_PK = 1

    name = models.CharField(max_length=150, blank=True, default='')
    address = models.TextField(blank=True, default='')
    phone = models.CharField(max_length=50, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    website = models.URLField(blank=True, default='')
    tax_id_label = models.CharField(max_length=30, blank=True, default='')
    tax_id = models.CharField(max_length=100, blank=True, default='')
    invoice_footer_note = models.CharField(
        max_length=255, blank=True, default='',
    )
    logo = models.ImageField(
        upload_to='company/', max_length=500, blank=True, null=True,
    )

    class Meta:
        verbose_name = 'company settings'
        verbose_name_plural = 'company settings'
        constraints = [
            models.CheckConstraint(
                check=models.Q(pk=1),
                name='meta_companysettings_singleton',
            ),
        ]
        permissions = [
            ('manage_company_settings', 'Can manage company settings'),
        ]

    def __str__(self):
        return self.name or 'Company settings'

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return obj
