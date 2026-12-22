# sms_api/services/welcome.py
"""Welcome SMS sent at sign-up (issue #692), like the welcome email."""
import logging

from sms_api.constants import SmsType
from sms_api.services.sms import SmsService, sms_sender_label

logger = logging.getLogger(__name__)


def queue_welcome_sms(user):
    """
    Queue the welcome SMS to the user's phone. Never raises: a failed
    welcome SMS must not fail the sign-up. Returns the SmsLog or None.
    """
    if not user.phone:
        return None
    name = (user.first_name or "").strip()
    greeting = f"Welcome to {sms_sender_label()}"
    if name:
        greeting += f", {name}"
    try:
        return SmsService.queue(
            sms_type=SmsType.WELCOME,
            recipient=user.phone,
            message=f"{greeting}! Your account is ready.",
            related_user=user,
            # Best effort: a broker error after the sign-up commits must
            # not fail the request; recovery re-dispatches the PENDING log.
            raise_errors=False,
        )
    except Exception:
        logger.exception(
            "Could not queue the welcome SMS for user %s.", user.pk
        )
        return None
