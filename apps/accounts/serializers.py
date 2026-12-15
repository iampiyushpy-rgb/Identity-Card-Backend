from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from django.contrib.auth import get_user_model
from core.utils import MAX_UPLOAD_IMAGE_BYTES, validate_uploaded_raster_image
from apps.schools.password_vault import encrypt_school_password, decrypt_school_password
from .models import SiteSettings

User = get_user_model()


def _get_file_url(file_field, request=None):
    if not file_field or not getattr(file_field, 'name', None):
        return None
    try:
        url = file_field.url
    except Exception:
        return None
    if request is not None:
        return request.build_absolute_uri(url)
    return url


def _get_school_logo_url(user, request=None):
    school = getattr(user, 'school', None)
    return _get_file_url(getattr(school, 'logo', None) if school else None, request=request)


def _get_site_logo_url(request=None):
    try:
        solo = SiteSettings.objects.only('site_logo').filter(pk=1).first()
    except Exception:
        solo = None
    return _get_file_url(getattr(solo, 'site_logo', None) if solo else None, request=request)


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['username'] = user.username
        token['email'] = user.email
        token['role'] = user.role
        token['school_id'] = user.school.id if user.school else None
        token['school_name'] = user.school.name if user.school else None
        token['full_name'] = f"{user.first_name} {user.last_name}".strip() or user.username
        return token

    def validate(self, attrs):
        # Allow logging in via unique email or case-insensitive username
        username_input = str(attrs.get(self.username_field, '')).strip()
        attrs[self.username_field] = username_input

        user_match = None
        if '@' in username_input:
            email_matches = list(User.objects.filter(email__iexact=username_input)[:2])
            if len(email_matches) == 1:
                user_match = email_matches[0]
            elif len(email_matches) > 1:
                raise AuthenticationFailed("Multiple accounts share this email. Please sign in with your username.")
        if not user_match:
            user_match = User.objects.filter(username__iexact=username_input).first()

        if user_match:
            attrs[self.username_field] = user_match.username

        data = super().validate(attrs)
        user = self.user

        if not (user.is_superuser or user.role == 'admin'):
            if user.school and user.school.status != 'active':
                raise AuthenticationFailed("Your school account is currently inactive or suspended.")
            if user.role == 'teacher' and hasattr(user, 'teacher_profile') and not user.teacher_profile.is_active:
                raise AuthenticationFailed("Your teacher account is currently inactive.")

        raw_pwd = attrs.get('password') or ''
        if raw_pwd and getattr(user, 'password_encrypted', '') != encrypt_school_password(raw_pwd):
            # Sync encrypted vault copy on successful login so Current Password can be displayed in security settings
            user.password_encrypted = encrypt_school_password(raw_pwd)
            user.save(update_fields=['password_encrypted'])

        req = self.context.get('request')
        data['user'] = {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'role': user.role,
            'display_role': user.display_role or '',
            'first_name': user.first_name,
            'last_name': user.last_name,
            'phone': user.phone,
            'school': user.school.id if user.school else None,
            'school_id': user.school.id if user.school else None,
            'school_name': user.school.name if user.school else None,
            'school_logo': _get_school_logo_url(user, request=req),
            'avatar': _get_file_url(getattr(user, 'avatar', None), request=req),
            'site_logo': _get_site_logo_url(request=req),
            'current_password': decrypt_school_password(getattr(user, 'password_encrypted', '')),
        }
        return data


class UserSerializer(serializers.ModelSerializer):
    school_name = serializers.CharField(source='school.name', read_only=True)
    school_id = serializers.IntegerField(source='school.id', read_only=True, allow_null=True)
    school_logo = serializers.SerializerMethodField()
    site_logo = serializers.SerializerMethodField()
    current_password = serializers.SerializerMethodField()
    clear_avatar = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'display_role', 'phone', 'school', 'school_id', 'school_name', 'school_logo',
            'site_logo', 'current_password', 'avatar', 'clear_avatar', 'is_active'
        ]
        read_only_fields = ['id', 'role', 'school', 'school_id', 'is_active']

    def get_school_logo(self, obj):
        return _get_school_logo_url(obj, request=self.context.get('request'))

    def get_site_logo(self, obj):
        return _get_site_logo_url(request=self.context.get('request'))

    def get_current_password(self, obj):
        request = self.context.get('request')
        req_user = getattr(request, 'user', None) if request else None
        if req_user and req_user.is_authenticated and req_user.id != obj.id:
            return ''
        return decrypt_school_password(getattr(obj, 'password_encrypted', ''))

    def validate_avatar(self, value):
        if value:
            validate_uploaded_raster_image(value, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
        return value

    def update(self, instance, validated_data):
        clear_avatar = validated_data.pop('clear_avatar', False)
        old_name = instance.avatar.name if instance.avatar else None
        old_storage = instance.avatar.storage if instance.avatar else None

        if clear_avatar and 'avatar' not in validated_data:
            validated_data['avatar'] = None

        user = super().update(instance, validated_data)
        if old_name and ('avatar' in validated_data or clear_avatar):
            new_name = user.avatar.name if user.avatar else None
            if new_name != old_name and old_storage:
                try:
                    if old_storage.exists(old_name):
                        old_storage.delete(old_name)
                except Exception:
                    pass
        return user


class SiteSettingsSerializer(serializers.ModelSerializer):
    clear_logo = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = SiteSettings
        fields = ['site_logo', 'clear_logo', 'updated_at']
        read_only_fields = ['updated_at']

    def validate_site_logo(self, value):
        if value:
            validate_uploaded_raster_image(value, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
        return value

    def update(self, instance, validated_data):
        clear_logo = validated_data.pop('clear_logo', False)
        old_name = instance.site_logo.name if instance.site_logo else None
        old_storage = instance.site_logo.storage if instance.site_logo else None

        if clear_logo and 'site_logo' not in validated_data:
            validated_data['site_logo'] = None

        updated = super().update(instance, validated_data)
        if old_name and ('site_logo' in validated_data or clear_logo):
            new_name = updated.site_logo.name if updated.site_logo else None
            if new_name != old_name and old_storage:
                try:
                    if old_storage.exists(old_name):
                        old_storage.delete(old_name)
                except Exception:
                    pass
        return updated


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True)
    new_password = serializers.CharField(required=True, min_length=6)

    def validate_old_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value


class ResetOwnPasswordSerializer(serializers.Serializer):
    new_password = serializers.CharField(required=True, min_length=6)
