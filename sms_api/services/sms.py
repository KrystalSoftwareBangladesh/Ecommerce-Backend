# sms_api/services/sms.py
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from rest_framework.exceptions import APIException, ValidationError

from EcommerceBackend.core.phone import (
    INVALID_PHONE_MESSAGE,
    is_valid_phone,
    normalize_phone,
)

from sms_api.constants import SenderType, SmsStatus
from sms_api.models import SmsLog
from sms_api.providers import SmsDeliveryError, get_provider


logger = logging.getLogger(__name__)

# The send task retries 3 times, 60 seconds apart.
STALE_SMS_AFTER = timedelta(minutes=15)
MAX_RECOVERY_ATTEMPTS = 3


class SmsGatewayUnavailable(APIException):
    status_code = 502
    default_detail = "The SMS gateway could not be reached."
    default_code = "sms_gateway_unavailable"


class SmsService:

    @staticmethod
    def queue(
        *,
        sms_type,
        recipient,
        message,
        related_user=None,
        created_by=None,
        metadata=None,
        redacted_message=None,
        campaign=None,
        sender_type=SenderType.MASKED,
        raise_errors=True,
    ):
        """
        Create an SmsLog and send it through Celery after commit.

        The dispatch runs after the surrounding transaction commits, so a
        broker error there is raised to the caller's request unless
        ``raise_errors=False`` (best-effort messages): it is then logged
        and the log stays PENDING for ``recover_stale_sms_logs``.

        A message that carries a secret (a verification code) passes a
        ``redacted_message``: the real text is only used to send, the API
        shows the redacted copy, and once the log is SENT or FAILED the
        stored message is replaced by it (``redact_finished_message``).
        """
        phone = normalize_phone(recipient)
        if not is_valid_phone(phone):
            raise ValidationError({"phone": [INVALID_PHONE_MESSAGE]})
        message = (message or "").strip()
        if not message:
            raise ValidationError({"message": ["A message is required."]})

        sms_log = SmsLog.objects.create(
            sms_type=sms_type,
            status=SmsStatus.PENDING,
            recipient=phone,
            message=message,
            sender_type=sender_type,
            provider=settings.SMS_PROVIDER,
            related_user=related_user,
            created_by=created_by,
            campaign=campaign,
            metadata={
                **(metadata or {}),
                **({"redacted_message": redacted_message}
                   if redacted_message else {}),
            },
        )
        transaction.on_commit(
            lambda: dispatch_send_task(
                sms_log.id, raise_errors=raise_errors))
        return sms_log

    @staticmethod
    def send(sms_log):
        """
        Hand one claimed (PROCESSING) log to its provider and record the
        answer. Raises `SmsDeliveryError` when the task should decide
        between retrying and failing.
        """
        provider = get_provider(sms_log.provider)
        try:
            result = provider.send(
                to=sms_log.recipient,
                message=sms_log.message,
                sender_type=sms_log.sender_type,
            )
        except SmsDeliveryError as exc:
            if exc.response:
                sms_log.provider_response = {"send": exc.response}
                sms_log.save(
                    update_fields=["provider_response", "updated_at"]
                )
            raise

        sms_log.provider_status = result.status_code
        sms_log.provider_response = {"send": result.raw}
        sms_log.provider_message_id = result.message_id
        update_fields = [
            "provider_status",
            "provider_response",
            "provider_message_id",
            "updated_at",
        ]
        if result.accepted:
            sms_log.status = SmsStatus.SENT
            sms_log.sent_at = timezone.now()
            sms_log.error_message = ""
            update_fields += ["status", "sent_at", "error_message"]
            sms_log.save(update_fields=update_fields)
            redact_finished_message(sms_log)
            return sms_log

        sms_log.save(update_fields=update_fields)
        raise SmsDeliveryError(
            f"Gateway refused the message: {result.status_code} "
            f"{result.status_text}".strip(),
            retryable=result.retryable,
        )


def redact_finished_message(sms_log):
    """Replace a secret message by its redacted copy once it is final."""
    redacted = sms_log.metadata.get("redacted_message")
    if redacted and sms_log.message != redacted:
        sms_log.message = redacted
        sms_log.save(update_fields=["message", "updated_at"])


def check_delivery(sms_log):
    """Ask the gateway for the log's delivery report and store it raw."""
    if not sms_log.provider_message_id:
        raise ValidationError(
            "This message has no gateway message ID, so its delivery "
            "cannot be checked."
        )
    try:
        report = get_provider(sms_log.provider).get_status(
            sms_log.provider_message_id
        )
    except SmsDeliveryError as exc:
        logger.exception(
            "Failed to fetch delivery status for SMS log %s from provider %s.",
            sms_log.pk,
            sms_log.provider,
        )
        raise SmsGatewayUnavailable(
            "SMS gateway is temporarily unavailable. Please try again later."
        ) from exc

    sms_log.delivery_report = report
    sms_log.delivery_checked_at = timezone.now()
    sms_log.save(update_fields=[
        "delivery_report",
        "delivery_checked_at",
        "updated_at",
    ])
    return sms_log


def sms_sender_label():
    """
    The store address shown at the start of an SMS: `FRONTEND_BASE_URL`
    (env.py), as in the signup email. Falls back to `PROJECT_NAME` when it
    is blank.
    """
    base_url = (getattr(settings, "FRONTEND_BASE_URL", "") or "").strip()
    return base_url.rstrip("/") or settings.PROJECT_NAME


def dispatch_send_task(sms_log_id, raise_errors=True):
    """
    Hand an SMS to Celery. If the broker is unreachable the log stays
    PENDING with the reason recorded, for `recover_stale_sms_logs`.
    """
    from sms_api.tasks import send_sms_task

    try:
        send_sms_task.delay(sms_log_id)
    except Exception as exc:
        logger.exception("Could not dispatch SMS log %s.", sms_log_id)
        SmsLog.objects.filter(
            pk=sms_log_id,
            status=SmsStatus.PENDING,
        ).update(
            error_message=f"Dispatch failed: {exc}",
            updated_at=timezone.now(),
        )
        if raise_errors:
            raise


def recover_stale_sms_logs(
    stale_after=STALE_SMS_AFTER,
    batch_size=100,
    max_attempts=MAX_RECOVERY_ATTEMPTS,
):
    """
    Stop SMS logs from staying PENDING or PROCESSING forever.

    - PROCESSING longer than `stale_after`: the worker died mid-send.
      The gateway may have accepted it, so it is FAILED, never resent.
    - PENDING longer than `stale_after`: never picked up. It is
      re-dispatched at most `max_attempts` times, then FAILED.
    """
    now = timezone.now()
    cutoff = now - stale_after

    stuck_ids = list(
        SmsLog.objects.filter(
            status=SmsStatus.PROCESSING,
            updated_at__lte=cutoff,
        ).order_by("id").values_list("id", flat=True)[:batch_size]
    )
    failed = SmsLog.objects.filter(
        id__in=stuck_ids,
        status=SmsStatus.PROCESSING,
    ).update(
        status=SmsStatus.FAILED,
        error_message=(
            "Stopped while processing; it may already have been "
            "sent, so it was not resent."
        ),
        updated_at=now,
    )

    redispatched = 0
    pending_ids = list(
        SmsLog.objects.filter(
            status=SmsStatus.PENDING,
            updated_at__lte=cutoff,
        ).order_by("id").values_list("id", flat=True)[:batch_size]
    )
    for log_id in pending_ids:
        with transaction.atomic():
            sms_log = (
                SmsLog.objects.select_for_update(skip_locked=True)
                .filter(
                    pk=log_id,
                    status=SmsStatus.PENDING,
                    updated_at__lte=cutoff,
                )
                .first()
            )
            if sms_log is None:
                continue
            attempts = sms_log.metadata.get("recovery_attempts", 0)
            if attempts >= max_attempts:
                sms_log.status = SmsStatus.FAILED
                sms_log.error_message = (
                    f"Not sent after {attempts} recovery attempts."
                )
                sms_log.save(update_fields=[
                    "status", "error_message", "updated_at",
                ])
                failed += 1
                continue
            sms_log.metadata = {
                **sms_log.metadata,
                "recovery_attempts": attempts + 1,
            }
            sms_log.save(update_fields=["metadata", "updated_at"])
        dispatch_send_task(log_id, raise_errors=False)
        redispatched += 1

    # Safety net: a log that ended without going through the send task
    # (a stale one failed above) still holds its secret message.
    for sms_log in SmsLog.objects.filter(
        status__in=[SmsStatus.SENT, SmsStatus.FAILED],
        metadata__has_key="redacted_message",
    ).order_by("id")[:batch_size]:
        redact_finished_message(sms_log)

    return {"redispatched": redispatched, "failed": failed}
