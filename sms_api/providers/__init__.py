# sms_api/providers/__init__.py
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from sms_api.providers.base import (
    SmsDeliveryError,
    SmsProvider,
    SmsSendResult,
)
from sms_api.providers.console import ConsoleSmsProvider
from sms_api.providers.songbird import SongbirdSmsProvider


PROVIDERS = {
    ConsoleSmsProvider.name: ConsoleSmsProvider,
    SongbirdSmsProvider.name: SongbirdSmsProvider,
}


def get_provider(name=None):
    """The provider called `name`, else the one `SMS_PROVIDER` selects."""
    name = name or settings.SMS_PROVIDER
    try:
        return PROVIDERS[name]()
    except KeyError:
        raise ImproperlyConfigured(
            f"Unknown SMS provider {name!r}; expected one of "
            f"{sorted(PROVIDERS)}."
        ) from None


__all__ = [
    "PROVIDERS",
    "SmsDeliveryError",
    "SmsProvider",
    "SmsSendResult",
    "get_provider",
]
