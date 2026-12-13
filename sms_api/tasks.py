# sms_api/tasks.py
from celery import shared_task
from django.utils import timezone

from sms_api.constants import SmsStatus
from sms_api.models import SmsLog
from sms_api.providers import SmsDeliveryError
from sms_api.services.sms import (
    SmsService,
    recover_stale_sms_logs,
    redact_finished_message,
)


def _fail(sms_log, error_message):
    sms_log.status = SmsStatus.FAILED
    sms_log.error_message = error_message
    sms_log.save(update_fields=["status", "error_message", "updated_at"])
    redact_finished_message(sms_log)


@shared_task(bind=True, max_retries=3)
def send_sms_task(self, sms_log_id):
    # Claim the log atomically: a duplicate or re-dispatched task for a
    # log already being sent, sent or failed does nothing, so this task
    # never sends an SMS twice.
    claimed = SmsLog.objects.filter(
        id=sms_log_id,
        status=SmsStatus.PENDING,
    ).update(
        status=SmsStatus.PROCESSING,
        updated_at=timezone.now(),
    )
    if not claimed:
        return

    sms_log = SmsLog.objects.get(id=sms_log_id)

    try:
        SmsService.send(sms_log)
    except SmsDeliveryError as exc:
        if exc.retryable and self.request.retries < self.max_retries:
            sms_log.status = SmsStatus.PENDING
            sms_log.error_message = str(exc)
            sms_log.save(
                update_fields=["status", "error_message", "updated_at"]
            )
            raise self.retry(exc=exc, countdown=60)
        _fail(sms_log, str(exc))
    except Exception as exc:
        # Not a gateway answer (a bug or bad configuration): retrying
        # cannot help, so fail the log instead of leaving it PROCESSING.
        _fail(sms_log, f"{type(exc).__name__}: {exc}")
        raise


@shared_task
def recover_stale_sms_logs_task():
    """Periodic task scheduled by Celery Beat (CELERY_BEAT_SCHEDULE)."""
    return recover_stale_sms_logs()


@shared_task
def dispatch_sms_campaigns_task():
    """
    Periodic task scheduled by Celery Beat: starts due scheduled campaigns
    and sends the next batch of every campaign that is due for one.
    """
    from sms_api.services.campaign import run_campaign_dispatch
    return run_campaign_dispatch()
