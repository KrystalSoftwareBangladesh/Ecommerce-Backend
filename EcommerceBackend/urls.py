"""
URL configuration for EcommerceBackend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path

from EcommerceBackend.health import health
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
    SpectacularRedocView,
)

urlpatterns = [
    # admin
    path('admin/', admin.site.urls),
    # wagtail admin (issue#463) — wagtail.urls is intentionally not
    # mounted: CMS pages are headless, read through the CMS API only
    path('cms-admin/', include('wagtail.admin.urls')),
    # documentation
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui"
    ),
    path(
        "redoc/",
        SpectacularRedocView.as_view(url_name="schema"),
        name="redoc"
    ),
    # platform liveness probe (issue#806) — answers both `/health` and
    # `/health/` because liveness probers use the un-slashed form
    re_path(r"^health/?$", health, name="health"),
    # apis
    # path('user/', include('user_api.urls')),
    # path('customer/', include('customer_api.urls')),
    path('api/', include('EcommerceBackend.all_urls')),
]
