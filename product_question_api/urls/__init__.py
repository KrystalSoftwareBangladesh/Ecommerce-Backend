# product_question_api/urls/__init__.py
from django.urls import path, include

from .v1 import urlpatterns as product_question_urlpatterns


urlpatterns = [
    path('v1/', include(product_question_urlpatterns)),
]
