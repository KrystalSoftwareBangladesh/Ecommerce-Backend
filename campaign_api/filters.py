# campaign_api/filters.py
import django_filters
from django.db.models import Q
from django.utils import timezone

from campaign_api.constants import CampaignPhase, CampaignState
from campaign_api.models import Campaign
from campaign_api.services.status import live_q


class CampaignFilter(django_filters.FilterSet):
    phase = django_filters.ChoiceFilter(
        choices=CampaignPhase.choices, method='filter_phase',
    )
    state = django_filters.ChoiceFilter(choices=CampaignState.choices)
    search = django_filters.CharFilter(method='filter_search')

    class Meta:
        model = Campaign
        fields = ['phase', 'state', 'search']

    def filter_phase(self, queryset, name, value):
        now = timezone.now()
        published = Q(state=CampaignState.PUBLISHED)
        return queryset.filter({
            CampaignPhase.DRAFT: Q(state=CampaignState.DRAFT),
            CampaignPhase.CANCELLED: Q(state=CampaignState.CANCELLED),
            CampaignPhase.SCHEDULED: published & Q(start_at__gt=now),
            CampaignPhase.LIVE: live_q(now),
            CampaignPhase.ENDED: published & Q(end_at__lte=now),
        }[value])

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(name__icontains=value) | Q(slug__icontains=value)
        )
