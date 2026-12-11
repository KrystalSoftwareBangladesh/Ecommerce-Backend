# sms_api/urls/__init__.py
from django.urls import path, include

from .v1 import urlpatterns as sms_urlpatterns


urlpatterns = [
    path('v1/', include(sms_urlpatterns)),
]
