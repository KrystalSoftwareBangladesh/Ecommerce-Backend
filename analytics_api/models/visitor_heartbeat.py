# analytics_api/models/visitor_heartbeat.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel


class VisitorHeartbeat(TimeStampedModel):
    """
    One row per anonymous storefront session currently (or recently)
    present. `session_id` is a client-generated identifier the storefront
    keeps in sessionStorage -- not a persistent cookie, not tied to any
    account. Rows are only ever upserted (never created per request), so
    the table grows with distinct sessions ever seen, not with request
    volume. `updated_at` (from TimeStampedModel) is the "last seen" time
    the live-visitors count filters on; there is no separate field for it.
    """

    session_id = models.CharField(max_length=64, unique=True, db_index=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'Visitor Heartbeat'
        verbose_name_plural = 'Visitor Heartbeats'
        permissions = [
            ('view_analytics_report', 'Can view analytics reports'),
        ]
