# sms_api/providers/console.py
import logging
import uuid

from sms_api.providers.base import SmsProvider, SmsSendResult


logger = logging.getLogger(__name__)


class ConsoleSmsProvider(SmsProvider):
    """Logs messages instead of sending them (development and tests)."""

    name = "console"

    def send(self, *, to, message, sender_type="MASKED"):
        message_id = f"console-{uuid.uuid4().hex[:12]}"
        logger.info(
            "SMS %s (%s) to %s: %s", message_id, sender_type, to, message)
        return SmsSendResult(
            accepted=True,
            message_id=message_id,
            status_code="0",
            status_text="LOGGED",
            raw={"provider": self.name},
        )

    def get_status(self, message_id):
        return {"provider": self.name, "messageid": message_id}
