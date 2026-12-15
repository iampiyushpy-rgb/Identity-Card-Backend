from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView
from .views import (
    CustomLoginView,
    CurrentUserProfileView,
    SiteBrandingView,
    ChangePasswordView,
    ResetOwnPasswordView,
)

urlpatterns = [
    path('login/', CustomLoginView.as_view(), name='token_obtain_pair'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('me/', CurrentUserProfileView.as_view(), name='user_profile'),
    path('branding/', SiteBrandingView.as_view(), name='site_branding'),
    path('change-password/', ChangePasswordView.as_view(), name='change_password'),
    path('reset-password/', ResetOwnPasswordView.as_view(), name='reset_password'),
]
