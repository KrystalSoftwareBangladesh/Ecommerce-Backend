# sms_api/providers/songbird.py
"""
Songbird Telecom SMSServer.

`POST {base}/sendtext` and `POST {base}/getstatus` with a JSON body, so
the keys never appear in a URL. The documented answer is
`{"Status": "<code>", "Text": "<text>", "Message_ID": "<id>"}`; `"0"` is
accepted. `101` (internal error) and `137` (TPS limit) are worth
retrying; every other code is a configuration or request problem.

`callerID` is the sender shown on the handset and the gateway refuses a
message without one (`-61 Invalid parameter`). A masked message sends the
registered mask (`SONGBIRD_SMS_CALLER_ID`); a non-masked message sends
`SONGBIRD_SMS_NON_MASKED_CALLER_ID`, a number the gateway has not
registered as a mask, so it delivers it from its own number (issues #753,
#755).
"""
from django.conf import settings

import requests
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError

from EcommerceBackend.core.phone import normalize_phone

from sms_api.constants import SenderType
from sms_api.providers.base import (
    SmsDeliveryError,
    SmsProvider,
    SmsSendResult,
)


ACCEPTED = "0"
RETRYABLE_STATUSES = {"101", "137"}


def to_songbird_number(phone):
    """`+8801XXXXXXXXX` or `01XXXXXXXXX` -> `8801XXXXXXXXX`."""
    digits = normalize_phone(phone).lstrip("+")
    if digits.startswith("0"):
        digits = "88" + digits
    return digits


def _never_reached_gateway(exc):
    """
    True only when the failure proves the request was not sent: a connect
    timeout, or a refused/unresolvable connection (urllib3 raises
    ``NewConnectionError``, a ``ConnectTimeoutError``, while still
    connecting). Any other ``ConnectionError`` (a dropped or reset
    connection, a remote that hung up) can happen after the gateway
    already received the message, so it is not safe to resend.
    """
    if isinstance(exc, requests.ConnectTimeout):
        return True
    cause = exc.args[0] if exc.args else None
    return (
        isinstance(cause, MaxRetryError)
        and isinstance(cause.reason, ConnectTimeoutError)
    )


class SongbirdSmsProvider(SmsProvider):
    name = "songbird"

    def __init__(self):
        self.base_url = (settings.SONGBIRD_SMS_BASE_URL or "").rstrip("/")
        self.api_key = settings.SONGBIRD_SMS_API_KEY
        self.secret_key = settings.SONGBIRD_SMS_SECRET_KEY
        self.caller_id = settings.SONGBIRD_SMS_CALLER_ID
        self.non_masked_caller_id = (
            settings.SONGBIRD_SMS_NON_MASKED_CALLER_ID)
        self.timeout = settings.SMS_TIMEOUT

    @staticmethod
    def _require(**settings_values):
        """Refuse to call the gateway while an env.py setting is blank."""
        missing = [name for name, value in settings_values.items()
                   if not value]
        if missing:
            raise SmsDeliveryError(
                "Songbird SMS is not configured: set "
                + ", ".join(missing) + " in env.py."
            )

    def _post(self, path, payload):
        try:
            response = requests.post(
                f"{self.base_url}/{path}",
                json=payload,
                timeout=self.timeout,
            )
        except requests.ConnectionError as exc:
            if _never_reached_gateway(exc):
                raise SmsDeliveryError(
                    "Could not reach the SMS gateway "
                    f"({type(exc).__name__}).",
                    retryable=True,
                ) from exc
            # Dropped after the request may have been sent: like a read
            # timeout, a resend could deliver the message twice.
            raise SmsDeliveryError(
                "The connection to the SMS gateway failed "
                f"({type(exc).__name__}). The message may have been sent, "
                "so it was not retried.",
            ) from exc
        except requests.Timeout as exc:
            # A read timeout: the gateway may already have accepted
            # the message, so sending again could deliver it twice.
            raise SmsDeliveryError(
                "The SMS gateway did not answer in time. The message "
                "may have been sent, so it was not retried.",
            ) from exc
        except requests.RequestException as exc:
            raise SmsDeliveryError(
                f"SMS gateway request failed ({type(exc).__name__}).",
            ) from exc

        if response.status_code >= 500:
            raise SmsDeliveryError(
                f"SMS gateway error (HTTP {response.status_code}).",
                retryable=True,
            )
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise SmsDeliveryError(
                f"Unexpected SMS gateway answer (HTTP "
                f"{response.status_code}).",
                response={"body": response.text[:500]},
            )
        return data

    @staticmethod
    def _status_text(data):
        """
        ``Text`` plus Songbird's human-readable ``StatusDescription``
        (e.g. "REJECTD (IP Not Allowed)"), so a refused send's error says
        why. The description is left out when blank or the same as Text.
        """
        text = str(data.get("Text") or "").strip()
        description = str(data.get("StatusDescription") or "").strip()
        if description and description.lower() != text.lower():
            return f"{text} ({description})" if text else description
        return text

    def send(self, *, to, message, sender_type=SenderType.MASKED):
        required = {
            "SONGBIRD_SMS_BASE_URL_SETTINGS": self.base_url,
            "SONGBIRD_SMS_API_KEY_SETTINGS": self.api_key,
            "SONGBIRD_SMS_SECRET_KEY_SETTINGS": self.secret_key,
        }
        # Each mode needs only its own sender value.
        if sender_type == SenderType.NON_MASKED:
            caller_id = self.non_masked_caller_id
            required["SONGBIRD_SMS_NON_MASKED_CALLER_ID_SETTINGS"] = caller_id
        else:
            caller_id = self.caller_id
            required["SONGBIRD_SMS_CALLER_ID_SETTINGS"] = caller_id
        self._require(**required)
        data = self._post("sendtext", {
            "apikey": self.api_key,
            "secretkey": self.secret_key,
            "callerID": caller_id,
            "toUser": to_songbird_number(to),
            "messageContent": message,
        })
        status_code = str(data.get("Status", "")).strip()
        return SmsSendResult(
            accepted=status_code == ACCEPTED,
            message_id=str(data.get("Message_ID") or ""),
            status_code=status_code,
            status_text=self._status_text(data),
            retryable=status_code in RETRYABLE_STATUSES,
            raw=data,
        )

    def get_status(self, message_id):
        self._require(
            SONGBIRD_SMS_BASE_URL_SETTINGS=self.base_url,
            SONGBIRD_SMS_API_KEY_SETTINGS=self.api_key,
            SONGBIRD_SMS_SECRET_KEY_SETTINGS=self.secret_key,
        )
        # The report's format is not documented: it is returned raw.
        return self._post("getstatus", {
            "apikey": self.api_key,
            "secretkey": self.secret_key,
            "messageid": str(message_id),
        })
