import os
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Sum
from .models import School
from .password_vault import encrypt_school_password
from .serializers import SchoolSerializer
from core.permissions import IsSuperAdmin, IsSchoolAdmin
from core.utils import OptionalResultsSetPagination


def _cleanup_school_media(media_files, school_id):
    """Remove all stored media files and empty per-school directories after commit."""
    for storage, name in media_files:
        try:
            if name and storage.exists(name):
                storage.delete(name)
        except Exception:
            pass

    media_root = getattr(settings, 'MEDIA_ROOT', None)
    if media_root:
        for folder in ('student_photos', 'teacher_photos', 'idcard_templates'):
            dir_path = os.path.join(str(media_root), folder, f'school_{school_id}')
            try:
                if os.path.isdir(dir_path) and not os.listdir(dir_path):
                    os.rmdir(dir_path)
            except Exception:
                pass


class SchoolViewSet(viewsets.ModelViewSet):
    serializer_class = SchoolSerializer
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['list', 'create', 'destroy', 'toggle_status', 'stats', 'bulk_reset_password']:
            return [IsSuperAdmin()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        base_qs = School.objects.prefetch_related('users', 'students', 'teachers', 'payments')
        if user.is_superuser or user.role == 'admin':
            return base_qs.all()
        elif user.school:
            return base_qs.filter(id=user.school.id)
        return School.objects.none()

    def perform_destroy(self, instance):
        """Delete a school along with all related tenant users, academic/student/payment records, and media."""
        school_id = instance.id
        User = get_user_model()

        media_files = []
        if instance.logo and instance.logo.name:
            media_files.append((instance.logo.storage, instance.logo.name))
        for student in instance.students.exclude(photo='').exclude(photo__isnull=True):
            if student.photo and student.photo.name:
                media_files.append((student.photo.storage, student.photo.name))
        for teacher in instance.teachers.exclude(photo='').exclude(photo__isnull=True):
            if teacher.photo and teacher.photo.name:
                media_files.append((teacher.photo.storage, teacher.photo.name))
        for tpl in instance.idcard_templates.all():
            if tpl.front_template and tpl.front_template.name:
                media_files.append((tpl.front_template.storage, tpl.front_template.name))
            if tpl.back_template and tpl.back_template.name:
                media_files.append((tpl.back_template.storage, tpl.back_template.name))

        with transaction.atomic():
            tenant_user_ids = set(
                instance.users.filter(is_superuser=False)
                .exclude(role='admin')
                .values_list('id', flat=True)
            )
            teacher_user_ids = set(
                instance.teachers.filter(user__is_superuser=False)
                .exclude(user__role='admin')
                .values_list('user_id', flat=True)
            )
            all_user_ids = {uid for uid in (tenant_user_ids | teacher_user_ids) if uid}

            instance.delete()

            if all_user_ids:
                User.objects.filter(id__in=all_user_ids, is_superuser=False).exclude(role='admin').delete()

            transaction.on_commit(lambda: _cleanup_school_media(media_files, school_id))

    @action(detail=True, methods=['post'], permission_classes=[IsSuperAdmin])
    def toggle_status(self, request, pk=None):
        school = self.get_object()
        school.status = 'inactive' if school.status == 'active' else 'active'
        school.save(update_fields=['status', 'updated_at'])
        return Response({"status": school.status, "message": f"School status updated to {school.status}"})

    @action(detail=False, methods=['post'], permission_classes=[IsSuperAdmin])
    def bulk_reset_password(self, request):
        """Assign a new password to the administrator account of one or more schools."""
        raw_school_ids = request.data.get('school_ids')
        raw_password = request.data.get('new_password')

        if not isinstance(raw_school_ids, list) or not raw_school_ids:
            return Response(
                {"school_ids": ["Please select at least one school."]},
                status=400,
            )

        try:
            school_ids = list(dict.fromkeys(int(sid) for sid in raw_school_ids))
        except (ValueError, TypeError):
            return Response(
                {"school_ids": ["Invalid school IDs provided."]},
                status=400,
            )

        new_password = raw_password.strip() if isinstance(raw_password, str) else ''
        if len(new_password) < 6:
            return Response(
                {"new_password": ["Password must be at least 6 characters long."]},
                status=400,
            )

        schools_map = {
            s.id: s
            for s in School.objects.filter(id__in=school_ids).prefetch_related('users')
        }

        updated_schools = []
        skipped_schools = []

        with transaction.atomic():
            for sid in school_ids:
                school = schools_map.get(sid)
                if not school:
                    skipped_schools.append({
                        "id": sid,
                        "name": f"School #{sid}",
                        "reason": "School not found.",
                    })
                    continue

                admin_user = next((u for u in school.users.all() if u.role == 'school'), None)
                if not admin_user:
                    skipped_schools.append({
                        "id": school.id,
                        "name": school.name,
                        "reason": "No school administrator account configured.",
                    })
                    continue

                admin_user.set_password(new_password)
                admin_user.save(update_fields=['password'])
                school.admin_password_encrypted = encrypt_school_password(new_password)
                school.save(update_fields=['admin_password_encrypted'])
                updated_schools.append({
                    "id": school.id,
                    "name": school.name,
                    "username": admin_user.username,
                })

        if not updated_schools:
            return Response(
                {
                    "detail": "None of the selected schools have a configured administrator account.",
                    "updated_count": 0,
                    "skipped_count": len(skipped_schools),
                    "updated_schools": [],
                    "skipped_schools": skipped_schools,
                },
                status=400,
            )

        return Response({
            "message": f"Password updated for {len(updated_schools)} school(s).",
            "updated_count": len(updated_schools),
            "skipped_count": len(skipped_schools),
            "updated_schools": updated_schools,
            "skipped_schools": skipped_schools,
        })

    @action(detail=False, methods=['get'], permission_classes=[IsSuperAdmin])
    def stats(self, request):
        total_schools = School.objects.count()
        active_schools = School.objects.filter(status='active').count()

        from apps.students.models import Student
        from apps.payments.models import Payment
        from apps.teachers.models import Teacher

        total_students = Student.objects.count()
        total_teachers = Teacher.objects.count()
        total_revenue = Payment.objects.filter(status='completed').aggregate(total=Sum('amount'))['total'] or 0

        all_schools = School.objects.prefetch_related('users', 'students', 'teachers', 'payments').order_by('-updated_at', '-created_at')
        serialized_schools = SchoolSerializer(all_schools, many=True, context={'request': request}).data
        approved_schools = [s for s in serialized_schools if s.get('all_students_approved')]
        recent_schools = serialized_schools[:5]
        return Response({
            "total_schools": total_schools,
            "active_schools": active_schools,
            "total_students": total_students,
            "total_teachers": total_teachers,
            "total_revenue": float(total_revenue),
            "approved_schools": approved_schools,
            "recent_schools": recent_schools,
        })
