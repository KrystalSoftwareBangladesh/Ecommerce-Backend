# price_watch_api/apps.py
from django.apps import AppConfig


class PriceWatchApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'price_watch_api'
    verbose_name = 'Competitor Price Watch'
