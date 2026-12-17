# sms_api/services/summary.py
"""Headline figures for the admin SMS pages (issue #764). Read-only."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, Min, Q
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from sms_api.constants import CampaignStatus, SmsStatus
from customer_api.models import CustomerProfile
from sms_api.services.campaign_health import count_stalled
from sms_api.models import (
    SmsCampaign, SmsContact, SmsContactList, SmsDoNotMessage, SmsLog,
)

PERIODS = ("today", "7d", "30d", "all")
DEFAULT_PERIOD = "7d"
_ROLLING_DAYS = {"7d": 7, "30d": 30}


def parse_period(value):
    """The `period` query value, `7d` when absent; anything else is a 400."""
    period = value or DEFAULT_PERIOD
    if period not in PERIODS:
        raise ValidationError(
            {"period": f"Use one of: {', '.join(PERIODS)}."})
    return period


def period_start(period):
    """Where the window begins, or None for all time.

    `today` is local midnight in `SMS_CAMPAIGN_TIMEZONE`; `7d` and `30d`
    are rolling windows ending now.
    """
    now = timezone.now()
    if period == "all":
        return None
    if period == "today":
        local = now.astimezone(ZoneInfo(settings.SMS_CAMPAIGN_TIMEZONE))
        return local.replace(hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=_ROLLING_DAYS[period])


def failure_rate(sent, failed):
    """Failed share of the finished messages in percent, or None."""
    finished = sent + failed
    if not finished:
        return None
    return round(failed * 100 / finished, 1)


def _status_counts():
    return {
        "total": Count("id"),
        "pending": Count("id", filter=Q(status=SmsStatus.PENDING)),
        "processing": Count("id", filter=Q(status=SmsStatus.PROCESSING)),
        "sent": Count("id", filter=Q(status=SmsStatus.SENT)),
        "failed": Count("id", filter=Q(status=SmsStatus.FAILED)),
    }


def message_summary(queryset, period):
    """Counts by status for `queryset` (an SmsLog queryset) in the window."""
    start = period_start(period)
    if start is not None:
        queryset = queryset.filter(created_at__gte=start)
    counts = queryset.order_by().aggregate(**_status_counts())
    counts["in_progress"] = counts["pending"] + counts["processing"]
    counts["failure_rate"] = failure_rate(counts["sent"], counts["failed"])
    counts["period"] = period
    return counts


def campaign_summary(period):
    """Campaigns by status, the next scheduled send and campaign messages."""
    by_status = dict(
        SmsCampaign.objects.order_by().values_list("status")
        .annotate(n=Count("id")))
    statuses = {
        value: by_status.get(value, 0) for value in CampaignStatus.values
    }
    next_scheduled_at = SmsCampaign.objects.filter(
        status=CampaignStatus.SCHEDULED,
    ).aggregate(at=Min("scheduled_at"))["at"]
    messages = message_summary(
        SmsLog.objects.filter(campaign__isnull=False), period)
    return {
        "period": period,
        "total": sum(statuses.values()),
        "by_status": statuses,
        "next_scheduled_at": next_scheduled_at,
        "stalled": count_stalled(),
        "messages": {
            key: messages[key]
            for key in ("total", "sent", "failed", "in_progress",
                        "failure_rate")
        },
    }


def contact_list_summary():
    """Imported lists and the numbers in them (soft-deleted lists excluded)."""
    return {
        "lists": SmsContactList.objects.filter(is_active=True).count(),
        "contacts": SmsContact.objects.filter(
            contact_list__is_active=True).count(),
    }


def do_not_message_summary():
    """Blocked numbers and active customers who opted out of promotions."""
    return {
        "blocked": SmsDoNotMessage.objects.count(),
        "customers_opted_out": CustomerProfile.objects.filter(
            is_active=True, sms_marketing_opt_out=True).count(),
    }
