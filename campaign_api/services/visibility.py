# campaign_api/services/visibility.py
"""What is shown on the storefront because of a campaign's window.

A banner or CMS page linked to a campaign is visible only while a linked
campaign is live; nothing is ever changed or deleted when a campaign
starts or ends. A banner or page no campaign links is unaffected.
"""
from django.db.models import Exists, OuterRef
from django.utils import timezone

from campaign_api.models import Campaign
from campaign_api.services.status import live_q


def banner_visibility_q(now=None):
    """
    ``Exists`` expressions for banners: linked to no active campaign, or
    to at least one that is live. ``Exists`` (not a join) so a banner in
    two campaigns is never listed twice.
    """
    now = now or timezone.now()
    linked = Campaign.objects.filter(is_active=True, banners=OuterRef('pk'))
    return ~Exists(linked) | Exists(linked.filter(live_q(now)))


def hidden_cms_page_ids(now=None):
    """
    Ids of CMS pages linked to an active campaign where none of the
    campaigns linking the page is live. Checked against the clock on
    every request, after any cache read, because a clock change never
    invalidates a cached payload.
    """
    now = now or timezone.now()
    live, linked = set(), set()
    rows = Campaign.objects.filter(
        is_active=True, cms_page__isnull=False,
    ).values_list('cms_page_id', 'state', 'start_at', 'end_at')
    for page_id, state, start_at, end_at in rows:
        linked.add(page_id)
        if (
            state == 'PUBLISHED' and start_at is not None
            and end_at is not None and start_at <= now < end_at
        ):
            live.add(page_id)
    return linked - live


def prune_navigation(nodes, hidden_item_ids):
    """
    Drop navigation nodes (with their subtree) whose item points at a
    hidden page. Matching is by item id, not slug: a cached payload keeps
    the slug the page had when it was built.
    """
    if not hidden_item_ids:
        return nodes
    return [
        dict(node, children=prune_navigation(
            node['children'], hidden_item_ids))
        for node in nodes
        if node.get('id') not in hidden_item_ids
    ]
