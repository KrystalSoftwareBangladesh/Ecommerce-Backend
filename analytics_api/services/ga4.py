# analytics_api/services/ga4.py
"""
Reads real sessions/conversion/channel/country data back from Google
Analytics 4 (the storefront already sends this data to GA4 via GTM --
see the frontend's docs/analytics/google-tag-manager.md). This does not
duplicate any tracking; it only reports on what GA4 already collected.

Requires a per-deployment GA4 property and a Google Cloud service
account with Viewer access on it (``GA4_PROPERTY_ID_SETTINGS`` /
``GA4_CREDENTIALS_PATH_SETTINGS`` in each deployment's own env.py).
Until those are set, ``get_traffic_report`` returns ``configured: False``
rather than raising, so every environment without them (including this
one) degrades cleanly instead of crashing the admin page.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

CACHE_TIMEOUT_SECONDS = 15 * 60
TOP_N = 5
GA4_SCOPES = ['https://www.googleapis.com/auth/analytics.readonly']


def _is_configured():
    return bool(
        getattr(settings, 'GA4_PROPERTY_ID', '')
        and getattr(settings, 'GA4_CREDENTIALS_PATH', '')
    )


def _empty_report(days, start_date, end_date, *, error=None):
    return {
        'configured': False,
        'error': error,
        'period': {
            'days': days, 'start_date': start_date, 'end_date': end_date,
        },
        'total_sessions': 0,
        'conversion_rate': 0.0,
        'channels': [],
        'countries': [],
    }


def get_traffic_report(days):
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    if not _is_configured():
        return _empty_report(
            days, start_date, end_date,
            error='GA4 is not configured for this deployment.',
        )

    cache_key = f'analytics_api:ga4_traffic:{settings.GA4_PROPERTY_ID}:{days}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        data = _fetch_report(days, start_date, end_date)
    except Exception:
        logger.exception('GA4 traffic report fetch failed')
        return _empty_report(
            days, start_date, end_date,
            error='Could not reach Google Analytics 4.',
        )

    cache.set(cache_key, data, timeout=CACHE_TIMEOUT_SECONDS)
    return data


def _fetch_report(days, start_date, end_date):
    from google.analytics.data_v1beta import BetaAnalyticsDataClient
    from google.analytics.data_v1beta.types import (
        DateRange, Dimension, Metric, RunReportRequest,
    )
    from google.oauth2 import service_account

    # Load the key from the configured path and hand it to the client, so
    # an unrelated GOOGLE_APPLICATION_CREDENTIALS already exported on the
    # server can never win over this deployment's setting (issue #875).
    credentials = service_account.Credentials.from_service_account_file(
        settings.GA4_CREDENTIALS_PATH,
        scopes=GA4_SCOPES,
    )
    client = BetaAnalyticsDataClient(credentials=credentials)
    property_path = f'properties/{settings.GA4_PROPERTY_ID}'
    date_range = DateRange(
        start_date=str(start_date), end_date=str(end_date)
    )

    totals_response = client.run_report(RunReportRequest(
        property=property_path,
        date_ranges=[date_range],
        metrics=[Metric(name='sessions'), Metric(name='conversions')],
    ))
    total_sessions = 0
    conversions = 0
    if totals_response.rows:
        row = totals_response.rows[0]
        total_sessions = int(float(row.metric_values[0].value))
        conversions = int(float(row.metric_values[1].value))
    conversion_rate = round(
        (conversions / total_sessions * 100) if total_sessions else 0.0, 2
    )

    channels_response = client.run_report(RunReportRequest(
        property=property_path,
        date_ranges=[date_range],
        dimensions=[Dimension(name='sessionDefaultChannelGroup')],
        metrics=[Metric(name='sessions')],
        limit=TOP_N,
    ))
    channels = [
        {
            'channel': row.dimension_values[0].value,
            'sessions': int(float(row.metric_values[0].value)),
        }
        for row in channels_response.rows
    ]

    countries_response = client.run_report(RunReportRequest(
        property=property_path,
        date_ranges=[date_range],
        dimensions=[Dimension(name='country')],
        metrics=[Metric(name='sessions')],
        limit=TOP_N,
    ))
    countries = [
        {
            'country': row.dimension_values[0].value,
            'sessions': int(float(row.metric_values[0].value)),
        }
        for row in countries_response.rows
    ]

    return {
        'configured': True,
        'error': None,
        'period': {
            'days': days, 'start_date': start_date, 'end_date': end_date,
        },
        'total_sessions': total_sessions,
        'conversion_rate': conversion_rate,
        'channels': channels,
        'countries': countries,
    }
