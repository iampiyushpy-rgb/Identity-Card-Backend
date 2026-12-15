import re
from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.db import transaction
from core.utils import USERNAME_PATTERN, MAX_UPLOAD_IMAGE_BYTES, validate_uploaded_raster_image
from apps.schools.password_vault import encrypt_school_password, decrypt_school_password
from .models import Teacher

User = get_user_model()


def validate_teacher_username(username, exclude_user_id=None):
    """Validate format and case-insensitive uniqueness of a teacher login username."""
    if not username:
        raise serializers.ValidationError({"username": ["Username cannot be empty."]})
    if not USERNAME_PATTERN.match(username):
        raise serializers.ValidationError({
            "username": ["Username may only contain letters, numbers, and @/./+/-/_ characters (no spaces)."]
        })
    qs = User.objects.filter(username__iexact=username)
    if exclude_user_id is not None:
        qs = qs.exclude(id=exclude_user_id)
    if qs.exists():
        raise serializers.ValidationError({"username": ["This username is already taken. Please choose another."]})
    return username


class AssignedSectionInfoSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    class_name = serializers.CharField(source='class_level.name')


class TeacherSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', required=False, allow_blank=True)
    email = serializers.EmailField(source='user.email', required=False, allow_blank=True, default='')
    first_name = serializers.CharField(source='user.first_name')
    last_name = serializers.CharField(source='user.last_name', required=False, allow_blank=True, default='')
    employee_id = serializers.CharField(required=False, allow_blank=True, default='')
    password = serializers.CharField(write_only=True, required=False, allow_blank=True, default='')
    current_password = serializers.SerializerMethodField()
    assigned_sections = serializers.SerializerMethodField()
    school_id = serializers.IntegerField(source='school.id', read_only=True)
    school_name = serializers.CharField(source='school.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    clear_photo = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = Teacher
        fields = [
            'id', 'school', 'school_id', 'school_name', 'employee_id', 'designation',
            'qualification', 'phone', 'address', 'dob', 'blood_group', 'father_name',
            'photo', 'clear_photo', 'joining_date', 'id_card_status', 'is_active',
            'username', 'email', 'first_name', 'last_name', 'full_name', 'password', 'current_password',
            'assigned_sections', 'created_at'
        ]
        read_only_fields = ['id', 'school', 'created_at']

    def get_full_name(self, obj):
        return obj.full_name

    def get_current_password(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return ''
        if not (user.is_superuser or getattr(user, 'role', '') in ('admin', 'school')):
            return ''
        target_user = getattr(obj, 'user', None)
        return decrypt_school_password(getattr(target_user, 'password_encrypted', '')) if target_user else ''

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable = data.copy()
        elif isinstance(data, dict):
            mutable = dict(data)
        else:
            mutable = data

        if isinstance(mutable, dict):
            for date_key in ('dob', 'joining_date'):
                if mutable.get(date_key) == '':
                    mutable[date_key] = None
        return super().to_internal_value(mutable)

    def validate_photo(self, value):
        if value:
            validate_uploaded_raster_image(value, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
        return value

    def get_assigned_sections(self, obj):
        sections = obj.assigned_sections.all()
        return [
            {
                'id': s.id,
                'name': s.name,
                'class_id': s.class_level.id,
                'class_name': s.class_level.name
            }
            for s in sections
        ]

    def validate_password(self, value):
        cleaned = (value or '').strip()
        if cleaned and len(cleaned) < 6:
            raise serializers.ValidationError("Password must be at least 6 characters long.")
        return cleaned

    def create(self, validated_data):
        validated_data.pop('clear_photo', None)
        user_data = validated_data.pop('user', {})
        raw_password = (validated_data.pop('password', None) or '').strip()
        password = raw_password or 'teacher123'

        request = self.context.get('request')
        school = request.user.school if request and hasattr(request.user, 'school') and request.user.school else validated_data.get('school')

        if not school and request:
            school_id = request.data.get('school') or request.data.get('school_id')
            if school_id:
                from apps.schools.models import School
                school = School.objects.filter(id=school_id).first()

        if not school:
            raise serializers.ValidationError({"school": "School association is required to create a faculty teacher."})

        first_name = (user_data.get('first_name') or validated_data.get('first_name') or '').strip()
        last_name = (user_data.get('last_name') or validated_data.get('last_name') or '').strip()

        custom_username = (user_data.get('username') or '').strip()
        if custom_username:
            username = validate_teacher_username(custom_username)
        else:
            clean_name = re.sub(r'[^a-zA-Z0-9]', '', first_name).lower() or 'teacher'
            school_prefix = f"{school.code.lower()}_" if school and school.code else ""
            base_username = f"{school_prefix}{clean_name}"
            username = base_username
            counter = 1
            while User.objects.filter(username__iexact=username).exists():
                username = f"{base_username}{counter}"
                counter += 1

        email = (user_data.get('email') or '').strip()

        if not validated_data.get('employee_id'):
            count = Teacher.objects.filter(school=school).count() + 1
            candidate_id = f"TCH-{count:03d}"
            while Teacher.objects.filter(school=school, employee_id=candidate_id).exists():
                count += 1
                candidate_id = f"TCH-{count:03d}"
            validated_data['employee_id'] = candidate_id

        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                email=email,
                first_name=first_name,
                last_name=last_name,
                password=password,
                role='teacher',
                school=school,
                is_active=validated_data.get('is_active', True),
                password_encrypted=encrypt_school_password(password),
            )
            teacher = Teacher.objects.create(user=user, school=school, **validated_data)
        return teacher

    @transaction.atomic
    def update(self, instance, validated_data):
        user_data = validated_data.pop('user', {})
        raw_password = (validated_data.pop('password', None) or '').strip()
        clear_photo = validated_data.pop('clear_photo', False)
        user = instance.user

        old_photo_name = instance.photo.name if instance.photo else None
        old_photo_storage = instance.photo.storage if instance.photo else None

        if clear_photo and 'photo' not in validated_data:
            validated_data['photo'] = None

        if 'username' in user_data:
            new_username = (user_data.get('username') or '').strip()
            if new_username != user.username:
                user.username = validate_teacher_username(new_username, exclude_user_id=user.id)
        if 'first_name' in user_data and user_data['first_name']:
            user.first_name = user_data['first_name'].strip()
        if 'last_name' in user_data:
            user.last_name = user_data['last_name'].strip()
        if 'email' in user_data:
            user.email = (user_data['email'] or '').strip()
        if raw_password:
            user.set_password(raw_password)
            user.password_encrypted = encrypt_school_password(raw_password)
        if 'is_active' in validated_data:
            user.is_active = validated_data['is_active']
        user.save()

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if old_photo_name and ('photo' in validated_data or clear_photo):
            new_photo_name = instance.photo.name if instance.photo else None
            if new_photo_name != old_photo_name and old_photo_storage:
                def _remove_old_photo(storage=old_photo_storage, name=old_photo_name):
                    try:
                        if storage.exists(name):
                            storage.delete(name)
                    except Exception:
                        pass
                transaction.on_commit(_remove_old_photo)
        return instance
