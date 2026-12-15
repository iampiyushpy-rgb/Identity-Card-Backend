from rest_framework import status, views, permissions
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView
from core.permissions import IsSuperAdmin
from apps.schools.password_vault import encrypt_school_password
from .models import SiteSettings
from .serializers import (
    CustomTokenObtainPairSerializer,
    UserSerializer,
    SiteSettingsSerializer,
    ChangePasswordSerializer,
    ResetOwnPasswordSerializer,
)

class CustomLoginView(TokenObtainPairView):
    """Custom login view returning user role and context with tokens."""
    serializer_class = CustomTokenObtainPairSerializer

class CurrentUserProfileView(views.APIView):
    """Retrieve and update current user's profile."""
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        serializer = UserSerializer(request.user, context={'request': request})
        return Response(serializer.data)

    def patch(self, request):
        serializer = UserSerializer(request.user, data=request.data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SiteBrandingView(views.APIView):
    """Public read and Super Admin write for platform website logo."""
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_permissions(self):
        if self.request.method == 'GET':
            return [permissions.AllowAny()]
        return [IsSuperAdmin()]

    def get(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, context={'request': request})
        return Response(serializer.data)

    def patch(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, data=request.data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

class ChangePasswordView(views.APIView):
    """Change current user's password."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        if serializer.is_valid():
            new_password = serializer.validated_data['new_password']
            request.user.set_password(new_password)
            request.user.password_encrypted = encrypt_school_password(new_password)
            request.user.save()
            if getattr(request.user, 'role', '') == 'school' and request.user.school_id:
                request.user.school.admin_password_encrypted = encrypt_school_password(new_password)
                request.user.school.save(update_fields=['admin_password_encrypted'])
            return Response({"detail": "Password updated successfully.", "current_password": new_password}, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SiteBrandingView(views.APIView):
    """Public read and Super Admin write for platform website logo."""
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_permissions(self):
        if self.request.method == 'GET':
            return [permissions.AllowAny()]
        return [IsSuperAdmin()]

    def get(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, context={'request': request})
        return Response(serializer.data)

    def patch(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, data=request.data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ResetOwnPasswordView(views.APIView):
    """Allow an authenticated user to reset their password without re-entering the old password."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ResetOwnPasswordSerializer(data=request.data)
        if serializer.is_valid():
            new_password = serializer.validated_data['new_password'].strip()
            if len(new_password) < 6:
                return Response({"new_password": ["Password must be at least 6 characters long."]}, status=status.HTTP_400_BAD_REQUEST)
            request.user.set_password(new_password)
            request.user.password_encrypted = encrypt_school_password(new_password)
            request.user.save()
            if getattr(request.user, 'role', '') == 'school' and request.user.school_id:
                request.user.school.admin_password_encrypted = encrypt_school_password(new_password)
                request.user.school.save(update_fields=['admin_password_encrypted'])
            return Response(
                {"detail": "Password reset successfully.", "current_password": new_password},
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SiteBrandingView(views.APIView):
    """Public read and Super Admin write for platform website logo."""
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_permissions(self):
        if self.request.method == 'GET':
            return [permissions.AllowAny()]
        return [IsSuperAdmin()]

    def get(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, context={'request': request})
        return Response(serializer.data)

    def patch(self, request):
        solo = SiteSettings.get_solo()
        serializer = SiteSettingsSerializer(solo, data=request.data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
