# meta_api/services/company.py
"""Company details printed on documents and emails.

Each value is the database value when set, else the matching env
setting (so existing deployments keep working unchanged), else the code
default. The invoice and the email footer keep their own name fallbacks:
``INVOICE_COMPANY_NAME`` and ``EMAIL_FOOTER_COMPANY_NAME``.
"""
from dataclasses import dataclass

from django.conf import settings
from PIL import Image as PILImage
from PIL import UnidentifiedImageError
from rest_framework.exceptions import ValidationError

from meta_api.models import CompanySettings

LOGO_MAX_BYTES = 2 * 1024 * 1024
LOGO_FORMATS = {'jpg': 'JPEG', 'jpeg': 'JPEG', 'png': 'PNG'}


@dataclass
class CompanyProfile:
    name: str
    email_footer_name: str
    address: str
    phone: str
    email: str
    website: str
    tax_id_label: str
    tax_id: str
    invoice_footer_note: str
    logo_path: str


def _logo_path(config):
    if config.logo:
        try:
            return config.logo.path
        except (NotImplementedError, ValueError):
            pass
    return settings.INVOICE_LOGO_PATH


def get_company_profile(config=None):
    config = config or CompanySettings.objects.filter(
        pk=CompanySettings.SINGLETON_PK,
    ).first() or CompanySettings()
    return CompanyProfile(
        name=config.name or settings.INVOICE_COMPANY_NAME,
        email_footer_name=(
            config.name or settings.EMAIL_FOOTER_COMPANY_NAME
        ),
        address=config.address or settings.INVOICE_ADDRESS,
        phone=config.phone or settings.INVOICE_PHONE,
        email=config.email or settings.INVOICE_EMAIL,
        website=config.website,
        tax_id_label=config.tax_id_label or settings.INVOICE_TAX_ID_LABEL,
        tax_id=config.tax_id or settings.INVOICE_TAX_ID,
        invoice_footer_note=(
            config.invoice_footer_note or settings.INVOICE_FOOTER_NOTE
        ),
        logo_path=_logo_path(config),
    )


def validate_logo_file(file):
    """Size, extension and real decoded format (never ``content_type``)."""
    if file.size > LOGO_MAX_BYTES:
        raise ValidationError({
            'logo': 'Logo is too large. Maximum size is 2 MB.',
        })
    name = file.name or ''
    extension = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    if extension not in LOGO_FORMATS:
        raise ValidationError({'logo': 'Logo must be a PNG or JPEG image.'})
    try:
        with PILImage.open(file) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError):
        raise ValidationError({'logo': 'Logo is not a valid image.'})
    finally:
        file.seek(0)
    if image_format != LOGO_FORMATS[extension]:
        raise ValidationError({
            'logo': 'Logo content does not match its file extension.',
        })


def save_logo(config, file, user):
    validate_logo_file(file)
    if config.logo:
        config.logo.delete(save=False)
    config.logo = file
    config.updated_by = user
    config.save()
    return config


def remove_logo(config, user):
    if config.logo:
        config.logo.delete(save=False)
    config.logo = None
    config.updated_by = user
    config.save()
    return config
