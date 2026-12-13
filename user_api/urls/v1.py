# user_api/urls/v1.py
from django.urls import path
from rest_framework.routers import DefaultRouter

from user_api.views import v1


router = DefaultRouter()


router.register('roles', v1.GroupViewSet, basename='roles')
router.register('users', v1.UserViewSet, basename='users')


urlpatterns = [
    path('auth/register/', v1.RegisterView.as_view(), name='register'),
    path('auth/login/', v1.LoginView.as_view(), name='login'),
    path('auth/logout/', v1.LogoutView.as_view(), name='logout'),
    path('auth/refresh/', v1.TokenRefreshView.as_view(), name='token-refresh'),
    path('users/me/change-password/', v1.ChangePasswordView.as_view(), name='change-password'),   # noqa
    path('users/me/', v1.UserProfileView.as_view(), name='user-profile'),
    path('permissions/', v1.PermissionListView.as_view(), name='permission-list'),       # noqa
    path('users/verify/', v1.UserExistenceCheckView.as_view(), name='user-existence-check'),   # noqa
    path(
        'auth/email-verification/request/',
        v1.EmailVerificationRequestView.as_view(),
        name='email-verification-request',
    ),
    path(
        'auth/email-verification/confirm/',
        v1.EmailVerificationConfirmView.as_view(),
        name='email-verification-confirm',
    ),
    path(
        'auth/email-verification/status/',
        v1.EmailVerificationStatusView.as_view(),
        name='email-verification-status',
    ),
    path(
        'auth/phone-verification/request/',
        v1.PhoneVerificationRequestView.as_view(),
        name='phone-verification-request',
    ),
    path(
        'auth/phone-verification/confirm/',
        v1.PhoneVerificationConfirmView.as_view(),
        name='phone-verification-confirm',
    ),
    path(
        'auth/phone-verification/status/',
        v1.PhoneVerificationStatusView.as_view(),
        name='phone-verification-status',
    ),
    path(
        'auth/password-reset/request/',
        v1.PasswordResetRequestView.as_view(),
        name='password-reset-request',
    ),
    path(
        'auth/password-reset/confirm/',
        v1.PasswordResetConfirmView.as_view(),
        name='password-reset-confirm',
    ),
]

urlpatterns += router.urls
