# campaign_api/services/status.py
"""Ask whether a campaign is live, and which are, from the clock."""
from django.db.models import Q
from django.utils import timezone

from campaign_api.constants import CampaignState
from campaign_api.models import Campaign


def live_q(now=None, prefix=''):
    """A ``Q`` for published, active campaigns that are live at ``now``."""
    now = now or timezone.now()
    return Q(**{
        prefix + 'state': CampaignState.PUBLISHED,
        prefix + 'is_active': True,
        prefix + 'start_at__lte': now,
        prefix + 'end_at__gt': now,
    })


def live_campaigns(now=None):
    return Campaign.objects.filter(live_q(now)).order_by('end_at', 'id')
