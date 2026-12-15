# sms_api/providers/base.py
from dataclasses import dataclass, field


class SmsDeliveryError(Exception):
    """
    The gateway could not take the message.

    `retryable` is True only when sending again cannot deliver the
    message twice (the request never reached the gateway, or the
    gateway said to try later).
    """

    def __init__(self, message, *, retryable=False, response=None):
        super().__init__(message)
        self.retryable = retryable
        self.response = response or {}


@dataclass
class SmsSendResult:
    """The gateway's answer to a send it accepted or refused."""

    accepted: bool
    message_id: str = ""
    status_code: str = ""
    status_text: str = ""
    retryable: bool = False
    raw: dict = field(default_factory=dict)


class SmsProvider:
    """A gateway adapter. Subclasses implement `send` and `get_status`."""

    name = ""

    def send(self, *, to, message, sender_type="MASKED"):
        """
        Send `message` to `to` (a normalised phone). `sender_type` is
        `MASKED` (with the sender ID) or `NON_MASKED` (without one).
        """
        raise NotImplementedError

    def get_status(self, message_id):
        """Return the gateway's raw delivery report for `message_id`."""
        raise NotImplementedError
