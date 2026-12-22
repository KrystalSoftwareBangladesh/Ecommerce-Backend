# analytics_api/services/presence.py
from datetime import timedelta

from django.utils import timezone

from analytics_api.models import VisitorHeartbeat

# A client heartbeats roughly every 25-30s; three missed beats and a
# session no longer counts as present.
PRESENCE_WINDOW = timedelta(seconds=90)


def record_heartbeat(session_id):
    """Upsert the session's last-seen time (`updated_at`, auto_now)."""
    VisitorHeartbeat.objects.update_or_create(session_id=session_id)


def get_live_visitor_count(now=None):
    now = now or timezone.now()
    count = VisitorHeartbeat.objects.filter(
        updated_at__gte=now - PRESENCE_WINDOW
    ).count()
    return {'count': count, 'as_of': now}
