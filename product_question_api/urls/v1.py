# product_question_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from product_question_api.views import v1

router = DefaultRouter()

router.register(
    r'product-questions',
    v1.ProductQuestionViewSet,
    basename='product-question',
)

urlpatterns = []
urlpatterns += router.urls
