# meta_api/urls/v1.py
from django.urls import path

from meta_api.views import v1


urlpatterns = [
    path('moderation-statuses/', v1.ModerationStatusListAPIView.as_view()),
    path('company-settings/', v1.CompanySettingsView.as_view()),
    path('company-settings/logo/', v1.CompanyLogoView.as_view()),
    path(
        'company-settings/public/',
        v1.PublicCompanySettingsView.as_view(),
    ),
    path('seo/sitemap-urls/', v1.SitemapUrlsAPIView.as_view()),
]
