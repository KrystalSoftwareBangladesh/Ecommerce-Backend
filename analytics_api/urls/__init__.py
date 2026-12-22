# analytics_api/urls/__init__.py
from django.urls import path, include

from .v1 import urlpatterns as analytics_urlpatterns


urlpatterns = [
    path('v1/', include(analytics_urlpatterns)),
]
