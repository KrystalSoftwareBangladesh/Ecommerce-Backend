# product_question_api/throttles.py
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class ProductQuestionGuestThrottle(AnonRateThrottle):
    """Asking is open to guests and can create a user: keep it slow."""

    scope = "product_question_guest"
    rate = "5/hour"


class ProductQuestionUserThrottle(UserRateThrottle):
    scope = "product_question_user"
    rate = "20/hour"

    def get_cache_key(self, request, view):
        # Guests are limited by ProductQuestionGuestThrottle only.
        if not request.user or not request.user.is_authenticated:
            return None
        return super().get_cache_key(request, view)
