# campaign_api/urls/v1.py
from django.urls import path
from rest_framework.routers import DefaultRouter

from campaign_api.views import v1


router = DefaultRouter()
router.register(r'campaigns', v1.CampaignViewSet, basename='campaign')

# Registered before the router: "public" is never a campaign id.
urlpatterns = [
    path(
        'campaigns/public/live/', v1.CampaignPublicLiveView.as_view(),
        name='campaign-public-live',
    ),
    path(
        'campaigns/public/<slug:slug>/',
        v1.CampaignPublicDetailView.as_view(),
        name='campaign-public-detail',
    ),
]
urlpatterns += router.urls
