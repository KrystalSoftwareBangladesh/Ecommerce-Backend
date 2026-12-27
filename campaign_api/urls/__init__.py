# campaign_api/urls/__init__.py
from django.urls import include, path

from .v1 import urlpatterns as campaign_urlpatterns


urlpatterns = [
    path('v1/', include(campaign_urlpatterns)),
]
