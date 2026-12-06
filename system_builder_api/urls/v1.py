# system_builder_api/urls/v1.py
from django.urls import path
from rest_framework.routers import DefaultRouter

from system_builder_api.views import v1


router = DefaultRouter()
router.register(
    r'system-builder/builders',
    v1.BuilderViewSet,
    basename='system-builder-builders',
)
router.register(
    r'system-builder/builder-steps',
    v1.BuilderStepViewSet,
    basename='system-builder-builder-steps',
)
router.register(
    r'system-builder/builder-step-groups',
    v1.BuilderStepGroupViewSet,
    basename='system-builder-builder-step-groups',
)
router.register(
    r'system-builder/builder-step-categories',
    v1.BuilderStepCategoryViewSet,
    basename='system-builder-builder-step-categories',
)

urlpatterns = []
urlpatterns += router.urls
urlpatterns += [
    path(
        'system-builder/builders/<str:builder_slug>/steps/'
        '<str:step_slug>/products/',
        v1.BuilderStepProductListView.as_view(),
        name='system-builder-step-products',
    ),
]
