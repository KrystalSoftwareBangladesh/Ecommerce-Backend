# campaign_api/apps.py
from django.apps import AppConfig


class CampaignApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'campaign_api'
    verbose_name = 'Sales Campaigns'
