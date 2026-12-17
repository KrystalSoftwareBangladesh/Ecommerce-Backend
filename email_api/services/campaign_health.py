# email_api/services/campaign_health.py
"""
Is a campaign still moving? Read-only: nothing is sent, changed or
cancelled here. Mirrors `sms_api.services.campaign_health`.

A campaign is *stalled* when the dispatcher is overdue: a `SENDING` one
whose `next_batch_at` passed more than `EMAIL_CAMPAIGN_STALL_AFTER`
seconds ago, or a `SCHEDULED` one that long past its `scheduled_at`.
Either means Celery Beat or the worker is probably not running.
"""
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from email_api.constants import CampaignStatus
from email_api.models import EmailCampaign


def stall_cutoff(now=None):
    """Anything due before this moment is overdue enough to be stalled."""
    now = now or timezone.now()
    return now - timedelta(seconds=settings.EMAIL_CAMPAIGN_STALL_AFTER)


def stalled_q(now=None):
    cutoff = stall_cutoff(now)
    return (
        Q(status=CampaignStatus.SENDING, next_batch_at__lt=cutoff)
        | Q(status=CampaignStatus.SCHEDULED, scheduled_at__lt=cutoff)
    )


def count_stalled(now=None):
    return EmailCampaign.objects.filter(stalled_q(now)).count()


def overdue_seconds(campaign, now=None):
    """Seconds the dispatcher is overdue for this campaign, or None."""
    now = now or timezone.now()
    if campaign.status == CampaignStatus.SENDING:
        due = campaign.next_batch_at
    elif campaign.status == CampaignStatus.SCHEDULED:
        due = campaign.scheduled_at
    else:
        return None
    if due is None or due >= stall_cutoff(now):
        return None
    return int((now - due).total_seconds())
