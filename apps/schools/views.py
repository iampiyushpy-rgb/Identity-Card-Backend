import os
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Sum, Count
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

        completed_payments = Payment.objects.filter(status='completed')
        total_revenue = completed_payments.aggregate(total=Sum('amount'))['total'] or 0
        regular_revenue = completed_payments.filter(payment_type='regular').aggregate(total=Sum('amount'))['total'] or 0
        advance_revenue = completed_payments.filter(payment_type='advance').aggregate(total=Sum('amount'))['total'] or 0
        pending_payments_agg = Payment.objects.filter(status='pending').aggregate(
            total=Sum('amount'),
            count=Count('id'),
        )

        all_schools = School.objects.prefetch_related(
            'users', 'students', 'teachers', 'payments', 'idcard_templates'
        ).order_by('-updated_at', '-created_at')
        serialized_schools = SchoolSerializer(all_schools, many=True, context={'request': request}).data
        approved_schools = [s for s in serialized_schools if s.get('all_students_approved')]
        recent_schools = serialized_schools[:5]

        student_status_counts = {
            'pending': 0,
            'approved': 0,
            'printed': 0,
            'delivered': 0,
            'completed': 0,
        }
        teacher_status_counts = {
            'pending': 0,
            'approved': 0,
            'printed': 0,
            'delivered': 0,
        }
        schools_with_student_template = 0
        schools_with_teacher_template = 0
        print_queue_schools = []
        serialized_by_id = {s['id']: s for s in serialized_schools}

        for school in all_schools:
            s_counts = {'pending': 0, 'approved': 0, 'printed': 0, 'delivered': 0, 'completed': 0}
            for stu in school.students.all():
                st = (stu.id_card_status or 'pending').lower()
                if st in s_counts:
                    s_counts[st] += 1
                    student_status_counts[st] += 1

            t_counts = {'pending': 0, 'approved': 0, 'printed': 0, 'delivered': 0}
            for tch in school.teachers.all():
                st = (tch.id_card_status or 'pending').lower()
                if st in t_counts:
                    t_counts[st] += 1
                    teacher_status_counts[st] += 1

            templates = list(school.idcard_templates.all())
            has_student_tpl = any(
                tpl.target_type == 'student' and (bool(tpl.front_svg_content) or bool(tpl.front_template))
                for tpl in templates
            )
            has_teacher_tpl = any(
                tpl.target_type == 'teacher' and (bool(tpl.front_svg_content) or bool(tpl.front_template))
                for tpl in templates
            )
            if has_student_tpl:
                schools_with_student_template += 1
            if has_teacher_tpl:
                schools_with_teacher_template += 1

            ready_to_print = s_counts['approved'] + t_counts['approved']
            awaiting_delivery = s_counts['printed'] + t_counts['printed']
            s_data = serialized_by_id.get(school.id, {})

            if ready_to_print > 0 or awaiting_delivery > 0:
                print_queue_schools.append({
                    'id': school.id,
                    'name': school.name,
                    'code': school.code,
                    'logo': s_data.get('logo'),
                    'city': school.city,
                    'state': school.state,
                    'status': school.status,
                    'total_students': s_data.get('total_students', 0),
                    'total_teachers': s_data.get('total_teachers', 0),
                    'approved_students_unprinted': s_counts['approved'],
                    'printed_students': s_counts['printed'],
                    'approved_teachers_unprinted': t_counts['approved'],
                    'printed_teachers': t_counts['printed'],
                    'ready_to_print_total': ready_to_print,
                    'awaiting_delivery_total': awaiting_delivery,
                    'has_student_template': has_student_tpl,
                    'has_teacher_template': has_teacher_tpl,
                    'balance_due': s_data.get('balance_due', 0),
                })

        print_queue_schools.sort(
            key=lambda item: (item['ready_to_print_total'], item['awaiting_delivery_total'], item['total_students']),
            reverse=True,
        )

        total_billed = round(sum(float(s.get('total_card_amount') or 0) for s in serialized_schools), 2)
        pending_dues = round(sum(float(s.get('balance_due') or 0) for s in serialized_schools), 2)
        advance_credit = round(sum(float(s.get('advance_credit') or 0) for s in serialized_schools), 2)

        return Response({
            "total_schools": total_schools,
            "active_schools": active_schools,
            "inactive_schools": max(0, total_schools - active_schools),
            "total_students": total_students,
            "total_teachers": total_teachers,
            "total_revenue": float(total_revenue),
            "regular_revenue": float(regular_revenue),
            "advance_revenue": float(advance_revenue),
            "total_billed": total_billed,
            "pending_dues": pending_dues,
            "advance_credit": advance_credit,
            "pending_payments_amount": float(pending_payments_agg['total'] or 0),
            "pending_payments_count": int(pending_payments_agg['count'] or 0),
            "student_status_counts": student_status_counts,
            "teacher_status_counts": teacher_status_counts,
            "template_coverage": {
                "student_templates": schools_with_student_template,
                "teacher_templates": schools_with_teacher_template,
                "total_schools": total_schools,
            },
            "print_queue_schools": print_queue_schools[:8],
            "print_queue_total_schools": len(print_queue_schools),
            "approved_schools": approved_schools,
            "recent_schools": recent_schools,
        })
