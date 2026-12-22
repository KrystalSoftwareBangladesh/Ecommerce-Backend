# analytics_api/apps.py
from django.apps import AppConfig


class AnalyticsApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'analytics_api'
    verbose_name = 'Analytics'
