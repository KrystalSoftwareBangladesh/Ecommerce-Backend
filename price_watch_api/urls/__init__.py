# price_watch_api/urls/__init__.py
from django.urls import path, include

from .v1 import urlpatterns as price_watch_urlpatterns


urlpatterns = [
    path('v1/', include(price_watch_urlpatterns)),
]
