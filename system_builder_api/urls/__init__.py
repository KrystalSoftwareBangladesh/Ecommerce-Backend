from django.urls import path, include

from .v1 import urlpatterns as system_builder_urlpatterns


urlpatterns = [
    path('v1/', include(system_builder_urlpatterns)),
]
