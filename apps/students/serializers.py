import json
import uuid
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from core.utils import MAX_UPLOAD_IMAGE_BYTES, validate_uploaded_raster_image
from .models import Student, StudentSessionHistory


class StudentSessionHistorySerializer(serializers.ModelSerializer):
    session_name = serializers.CharField(source='session.name', read_only=True)
    class_name = serializers.CharField(source='class_level.name', read_only=True)
    section_name = serializers.CharField(source='section.name', read_only=True)

    class Meta:
        model = StudentSessionHistory
        fields = ['id', 'session', 'session_name', 'class_level', 'class_name', 'section', 'section_name', 'roll_number', 'created_at']


class StudentSerializer(serializers.ModelSerializer):
    admission_number = serializers.CharField(required=False, allow_blank=True, default='')
    gender = serializers.ChoiceField(choices=Student.GENDER_CHOICES, required=False, default='Male')
    dob = serializers.DateField(required=False, allow_null=True)
    blood_group = serializers.CharField(required=False, allow_blank=True, allow_null=True, default='')
    clear_photo = serializers.BooleanField(write_only=True, required=False, default=False)
    full_name = serializers.ReadOnlyField()
    class_name = serializers.CharField(source='current_class.name', read_only=True)
    section_name = serializers.CharField(source='current_section.name', read_only=True)
    session_name = serializers.CharField(source='current_session.name', read_only=True)
    school_name = serializers.CharField(source='school.name', read_only=True)
    school_code = serializers.CharField(source='school.code', read_only=True)
    school_address = serializers.CharField(source='school.address', read_only=True)
    school_phone = serializers.CharField(source='school.phone', read_only=True)
    principal_name = serializers.CharField(source='school.principal_name', read_only=True)
    session_history = StudentSessionHistorySerializer(many=True, read_only=True)

    class Meta:
        model = Student
        fields = [
            'id', 'school', 'school_name', 'school_code', 'school_address', 'school_phone', 'principal_name',
            'admission_number', 'roll_number', 'first_name', 'last_name', 'full_name', 'gender',
            'dob', 'blood_group', 'father_name', 'mother_name',
            'emergency_contact', 'address', 'photo', 'clear_photo', 'photo_number',
            'current_session', 'session_name',
            'current_class', 'class_name',
            'current_section', 'section_name',
            'extra_fields',
            'id_card_status', 'is_active', 'session_history',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'school', 'created_at', 'updated_at']

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable = data.copy()
        elif isinstance(data, dict):
            mutable = dict(data)
        else:
            mutable = data

        if isinstance(mutable, dict):
            for nullable_field in ('dob', 'current_section', 'current_session', 'current_class'):
                if mutable.get(nullable_field) == '':
                    mutable[nullable_field] = None
            if mutable.get('gender') == '':
                mutable['gender'] = 'Male'
            if mutable.get('extra_fields') == '':
                mutable['extra_fields'] = {}
            elif isinstance(mutable.get('extra_fields'), str):
                try:
                    mutable['extra_fields'] = json.loads(mutable['extra_fields'])
                except (ValueError, TypeError):
                    pass

        return super().to_internal_value(mutable)

    def validate_photo(self, value):
        if value:
            validate_uploaded_raster_image(value, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
        return value

    def _resolve_school(self, request):
        user = request.user if request else None
        if user and (user.is_superuser or user.role == 'admin'):
            school_id = request.data.get('school') or request.data.get('school_id')
            if school_id:
                from apps.schools.models import School
                return get_object_or_404(School, id=school_id)
        if user and hasattr(user, 'school') and user.school:
            return user.school
        if self.instance:
            return self.instance.school
        return None

    def validate(self, attrs):
        request = self.context.get('request')
        user = request.user if request else None
        school = self._resolve_school(request)

        if 'first_name' in attrs:
            attrs['first_name'] = (attrs['first_name'] or '').strip()
            if not attrs['first_name']:
                raise serializers.ValidationError({"first_name": "Student name is required."})

        section = attrs.get('current_section')
        if 'current_section' not in attrs and self.instance:
            section = self.instance.current_section

        class_level = attrs.get('current_class')
        if 'current_class' not in attrs and self.instance:
            class_level = self.instance.current_class

        session = attrs.get('current_session')
        if 'current_session' not in attrs and self.instance:
            session = self.instance.current_session

        if not self.partial and not class_level:
            raise serializers.ValidationError({"current_class": "Class is required."})

        if not school and not self.instance:
            raise serializers.ValidationError({"school": "School association is required to create a student."})

        adm_no = (attrs.get('admission_number') or '').strip()
        if adm_no and school:
            qs = Student.objects.filter(school=school, admission_number=adm_no)
            if self.instance:
                qs = qs.exclude(id=self.instance.id)
            if qs.exists():
                raise serializers.ValidationError({
                    "admission_number": "A student with this admission number already exists in this school."
                })

        if section and class_level and section.class_level_id != class_level.id:
            raise serializers.ValidationError({
                "current_section": f"Selected section '{section.name}' does not belong to class '{class_level.name}'."
            })

        if school and user and not (user.is_superuser or user.role == 'admin'):
            if class_level and class_level.school_id != school.id:
                raise serializers.ValidationError({"current_class": "Class does not belong to your school."})
            if section and section.school_id != school.id:
                raise serializers.ValidationError({"current_section": "Section does not belong to your school."})
            if session and session.school_id != school.id:
                raise serializers.ValidationError({"current_session": "Session does not belong to your school."})

        if user and user.role == 'teacher':
            if not hasattr(user, 'teacher_profile'):
                raise serializers.ValidationError({"detail": "Teacher profile not found."})
            assigned_sections = list(user.teacher_profile.assigned_sections.all())
            assigned_section_ids = [s.id for s in assigned_sections]
            assigned_class_ids = [s.class_level_id for s in assigned_sections]

            if section and section.id not in assigned_section_ids:
                raise serializers.ValidationError({
                    "current_section": "You are only permitted to manage students in your assigned class section."
                })

            if class_level and class_level.id not in assigned_class_ids:
                raise serializers.ValidationError({
                    "current_class": "You are only permitted to manage students in your assigned class."
                })

            if 'id_card_status' in attrs:
                new_status = attrs['id_card_status']
                prev_status = self.instance.id_card_status if self.instance else 'pending'
                if new_status != prev_status and new_status in ('printed', 'delivered', 'completed'):
                    raise PermissionDenied("Teachers can only mark ID cards as Pending or Approved.")

        return attrs

    def _generate_admission_number(self, school):
        prefix = f"ADM-{(school.code or 'SCH').upper()}"
        seq = Student.objects.filter(school=school).count() + 1
        candidate = f"{prefix}-{seq:04d}"
        while Student.objects.filter(school=school, admission_number=candidate).exists():
            seq += 1
            candidate = f"{prefix}-{seq:04d}"
            if seq > 99999:
                candidate = f"{prefix}-{uuid.uuid4().hex[:6].upper()}"
                break
        return candidate

    def create(self, validated_data):
        validated_data.pop('clear_photo', False)
        request = self.context.get('request')
        school = self._resolve_school(request)
        if not school:
            raise serializers.ValidationError({"school": "School association is required."})
        validated_data['school'] = school

        adm_no = (validated_data.get('admission_number') or '').strip()
        if not adm_no:
            adm_no = self._generate_admission_number(school)
        validated_data['admission_number'] = adm_no

        student = super().create(validated_data)

        if student.current_session and student.current_class:
            StudentSessionHistory.objects.create(
                student=student,
                session=student.current_session,
                class_level=student.current_class,
                section=student.current_section,
                roll_number=student.roll_number
            )
        return student

    def update(self, instance, validated_data):
        clear_photo = validated_data.pop('clear_photo', False)
        if 'admission_number' in validated_data and not (validated_data['admission_number'] or '').strip():
            validated_data['admission_number'] = instance.admission_number

        if clear_photo:
            if instance.photo:
                instance.photo.delete(save=False)
            validated_data['photo'] = None
        elif validated_data.get('photo') and instance.photo:
            instance.photo.delete(save=False)

        student = super().update(instance, validated_data)
        student.refresh_from_db()

        if student.current_session and student.current_class:
            history_entry = (
                StudentSessionHistory.objects.filter(
                    student=student, session=student.current_session
                )
                .order_by('-created_at')
                .first()
            )
            if history_entry:
                history_entry.class_level = student.current_class
                history_entry.section = student.current_section
                history_entry.roll_number = student.roll_number
                history_entry.save(update_fields=['class_level', 'section', 'roll_number'])
            else:
                StudentSessionHistory.objects.create(
                    student=student,
                    session=student.current_session,
                    class_level=student.current_class,
                    section=student.current_section,
                    roll_number=student.roll_number,
                )
        return student


class SessionChangeSerializer(serializers.Serializer):
    student_ids = serializers.ListField(child=serializers.IntegerField(), required=True)
    target_session_id = serializers.IntegerField(required=True)
    target_class_id = serializers.IntegerField(required=True)
    target_section_id = serializers.IntegerField(required=False, allow_null=True)
