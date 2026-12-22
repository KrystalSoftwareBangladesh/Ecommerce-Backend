# analytics_api/services/__init__.py
from .presence import record_heartbeat, get_live_visitor_count
from .ga4 import get_traffic_report


__all__ = [
    'record_heartbeat',
    'get_live_visitor_count',
    'get_traffic_report',
]
