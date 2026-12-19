import os
import re
import json
import datetime
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from .models import Teacher
from .serializers import TeacherSerializer, validate_teacher_username
from apps.schools.models import School
from apps.schools.password_vault import encrypt_school_password, decrypt_school_password
from core.permissions import IsSchoolOrTeacher, IsSchoolAdmin, IsSuperAdmin
from core.utils import (
    OptionalResultsSetPagination,
    ALLOWED_IMAGE_EXTENSIONS,
    MAX_UPLOAD_IMAGE_BYTES,
    validate_raster_bytes,
)

User = get_user_model()


def _parse_optional_date(raw_val):
    if not raw_val:
        return None
    if isinstance(raw_val, (datetime.date, datetime.datetime)):
        return raw_val.date() if isinstance(raw_val, datetime.datetime) else raw_val
    if isinstance(raw_val, str):
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%m/%d/%Y', '%Y/%m/%d', '%d %b %Y', '%d-%b-%Y'):
            try:
                return datetime.datetime.strptime(raw_val.strip(), fmt).date()
            except ValueError:
                pass
    return None


class TeacherViewSet(viewsets.ModelViewSet):
    serializer_class = TeacherSerializer
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'me']:
            return [IsSchoolOrTeacher()]
        if self.action in ['bulk_import', 'bulk_photo_import']:
            return [IsSuperAdmin()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        base_qs = Teacher.objects.select_related('user', 'school').prefetch_related('assigned_sections__class_level')
        if user.is_superuser or user.role == 'admin':
            school_id = self.request.query_params.get('school_id')
            qs = base_qs.filter(school_id=school_id) if school_id else base_qs.all()
        elif user.role == 'school' and user.school:
            qs = base_qs.filter(school=user.school)
        elif user.role == 'teacher' and hasattr(user, 'teacher_profile'):
            qs = base_qs.filter(id=user.teacher_profile.id)
        else:
            return Teacher.objects.none()

        designation = (self.request.query_params.get('designation') or '').strip()
        if designation:
            if designation.lower() == 'teacher':
                qs = qs.filter(Q(designation__iexact='Teacher') | Q(designation__isnull=True) | Q(designation=''))
            else:
                qs = qs.filter(designation__iexact=designation)

        card_status = (self.request.query_params.get('id_card_status') or '').strip().lower()
        if card_status:
            if card_status == 'all_approved':
                qs = qs.filter(id_card_status__in=['approved', 'printed', 'delivered', 'completed'])
            elif card_status == 'all_printed':
                qs = qs.filter(id_card_status__in=['printed', 'delivered', 'completed'])
            else:
                qs = qs.filter(id_card_status=card_status)

        is_active = (self.request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'active', 'true', '1'}:
            qs = qs.filter(user__is_active=True)
        elif is_active in {'inactive', 'false', '0'}:
            qs = qs.filter(user__is_active=False)

        search = (self.request.query_params.get('search') or '').strip()
        if search:
            for token in search.split():
                qs = qs.filter(
                    Q(user__first_name__icontains=token) |
                    Q(user__last_name__icontains=token) |
                    Q(user__username__icontains=token) |
                    Q(employee_id__icontains=token) |
                    Q(designation__icontains=token) |
                    Q(qualification__icontains=token) |
                    Q(phone__icontains=token)
                )

        return qs.order_by('user__first_name', 'employee_id', 'id')

    @action(detail=False, methods=['get'], permission_classes=[IsSchoolOrTeacher])
    def summary(self, request):
        """Aggregate teacher counts by card status and designation for paginated views."""
        user = request.user
        base_qs = Teacher.objects.all()
        if user.is_superuser or user.role == 'admin':
            school_id = request.query_params.get('school_id')
            if school_id:
                base_qs = base_qs.filter(school_id=school_id)
        elif user.role == 'school' and user.school:
            base_qs = base_qs.filter(school=user.school)
        elif user.role == 'teacher' and hasattr(user, 'teacher_profile'):
            base_qs = base_qs.filter(id=user.teacher_profile.id)
        else:
            base_qs = Teacher.objects.none()

        approved_statuses = {'approved', 'printed', 'delivered', 'completed'}
        printed_statuses = {'printed', 'delivered', 'completed'}

        agg_rows = base_qs.values('designation', 'id_card_status').annotate(cnt=Count('id'))
        total = 0
        approved = 0
        printed = 0
        desig_map = {}

        for row in agg_rows:
            cnt = int(row['cnt'] or 0)
            desig = (row['designation'] or 'Teacher').strip() or 'Teacher'
            st = (row['id_card_status'] or 'pending').lower()
            is_app = st in approved_statuses
            is_prt = st in printed_statuses

            total += cnt
            if is_app:
                approved += cnt
            if is_prt:
                printed += cnt

            if desig not in desig_map:
                desig_map[desig] = {'name': desig, 'total': 0, 'approved': 0, 'pending': 0}
            desig_map[desig]['total'] += cnt
            if is_app:
                desig_map[desig]['approved'] += cnt
            else:
                desig_map[desig]['pending'] += cnt

        designations = sorted(desig_map.values(), key=lambda d: (-d['total'], d['name']))
        return Response({
            'total': total,
            'approved': approved,
            'printed': printed,
            'pending': total - approved,
            'designations': designations,
        })

    @transaction.atomic
    def perform_destroy(self, instance):
        user = instance.user
        photo_storage = instance.photo.storage if instance.photo else None
        photo_name = instance.photo.name if instance.photo else None
        instance.delete()
        if user:
            user.delete()
        if photo_storage and photo_name:
            def _delete_photo():
                try:
                    if photo_storage.exists(photo_name):
                        photo_storage.delete(photo_name)
                except Exception:
                    pass
            transaction.on_commit(_delete_photo)

    @action(detail=False, methods=['post'])
    def bulk_status_update(self, request):
        """Update ID card status for multiple teachers."""
        teacher_ids = request.data.get('teacher_ids', [])
        new_status = request.data.get('status', 'printed')
        if new_status not in ['pending', 'approved', 'printed', 'delivered']:
            return Response({"error": "Invalid status."}, status=status.HTTP_400_BAD_REQUEST)

        teachers = self.get_queryset().filter(id__in=teacher_ids)
        count = teachers.update(id_card_status=new_status)
        return Response({"message": f"Updated {count} teacher ID card statuses to '{new_status}'."})

    @action(detail=False, methods=['post'], permission_classes=[IsSuperAdmin])
    def bulk_import(self, request):
        """Bulk import teachers from Excel / JSON rows for a school (Super Admin)."""
        school_id = request.data.get('school_id')
        if not school_id:
            return Response({"detail": "school_id is required for teacher import."}, status=status.HTTP_400_BAD_REQUEST)
        school = get_object_or_404(School, id=school_id)

        rows = request.data.get('teachers', [])
        if not rows or not isinstance(rows, list):
            return Response({"detail": "Invalid or empty teachers list provided."}, status=status.HTTP_400_BAD_REQUEST)

        created_count = 0
        updated_count = 0
        errors = []

        for idx, item in enumerate(rows):
            if not isinstance(item, dict):
                continue

            raw_first = str(item.get('first_name') or '').strip()[:100]
            raw_last = str(item.get('last_name') or '').strip()[:100]
            raw_full = str(item.get('full_name') or item.get('name') or item.get('teacher_name') or '').strip()

            if not raw_first and raw_full:
                parts = raw_full.split(None, 1)
                raw_first = parts[0][:100]
                raw_last = (parts[1] if len(parts) > 1 else '')[:100]
            elif not raw_first:
                raw_first = f"Teacher {idx + 1}"

            emp_id = str(
                item.get('employee_id') or item.get('emp_id') or item.get('teacher_id') or ''
            ).strip()[:50]
            designation = str(item.get('designation') or item.get('role') or 'Teacher').strip()[:100] or 'Teacher'
            qualification = str(item.get('qualification') or '').strip()[:100] or None
            phone = str(item.get('phone') or item.get('mobile') or item.get('emergency_contact') or '').strip()[:20] or None
            email = str(item.get('email') or '').strip()[:254]
            address = str(item.get('address') or '').strip() or None
            father_name = str(item.get('father_name') or item.get('guardian') or '').strip()[:150] or None
            blood_group = str(item.get('blood_group') or item.get('blood') or '').strip().upper()[:10] or None
            dob = _parse_optional_date(item.get('dob') or item.get('date_of_birth'))
            joining_date = _parse_optional_date(item.get('joining_date') or item.get('join_date'))

            try:
                with transaction.atomic():
                    existing = None
                    if emp_id:
                        existing = Teacher.objects.filter(school=school, employee_id=emp_id).select_related('user').first()

                    if existing:
                        user = existing.user
                        user.first_name = raw_first
                        user.last_name = raw_last
                        if email:
                            user.email = email
                        user.save(update_fields=['first_name', 'last_name', 'email'])

                        existing.designation = designation
                        if qualification is not None:
                            existing.qualification = qualification
                        if phone is not None:
                            existing.phone = phone
                        if address is not None:
                            existing.address = address
                        if father_name is not None:
                            existing.father_name = father_name
                        if blood_group is not None:
                            existing.blood_group = blood_group
                        if dob is not None:
                            existing.dob = dob
                        if joining_date is not None:
                            existing.joining_date = joining_date
                        existing.save()
                        updated_count += 1
                    else:
                        if not emp_id:
                            count = Teacher.objects.filter(school=school).count() + 1
                            candidate = f"TCH-{count:03d}"
                            while Teacher.objects.filter(school=school, employee_id=candidate).exists():
                                count += 1
                                candidate = f"TCH-{count:03d}"
                            emp_id = candidate

                        custom_username = str(item.get('username') or '').strip()
                        if custom_username and not User.objects.filter(username__iexact=custom_username).exists():
                            username = custom_username
                        else:
                            clean_name = re.sub(r'[^a-zA-Z0-9]', '', raw_first).lower() or 'teacher'
                            prefix = f"{school.code.lower()}_" if school.code else ""
                            base_u = f"{prefix}{clean_name}"
                            username = base_u
                            c = 1
                            while User.objects.filter(username__iexact=username).exists():
                                username = f"{base_u}{c}"
                                c += 1

                        raw_password = str(item.get('password') or '').strip() or 'teacher123'
                        user = User.objects.create_user(
                            username=username,
                            email=email,
                            first_name=raw_first,
                            last_name=raw_last,
                            password=raw_password,
                            role='teacher',
                            school=school,
                            is_active=True,
                            password_encrypted=encrypt_school_password(raw_password),
                        )
                        Teacher.objects.create(
                            user=user,
                            school=school,
                            employee_id=emp_id,
                            designation=designation,
                            qualification=qualification,
                            phone=phone,
                            address=address,
                            father_name=father_name,
                            blood_group=blood_group,
                            dob=dob,
                            joining_date=joining_date,
                        )
                        created_count += 1
            except Exception as exc:
                errors.append({"row": idx + 1, "name": raw_first, "error": str(exc)})

        return Response({
            "message": f"Imported {created_count} new teacher(s), updated {updated_count} teacher(s).",
            "created_count": created_count,
            "updated_count": updated_count,
            "total_processed": created_count + updated_count,
            "errors": errors,
        })

    @action(detail=False, methods=['post'], permission_classes=[IsSuperAdmin])
    def bulk_photo_import(self, request):
        """Match and upload photos to teachers by filename / Employee ID."""
        school_id = request.data.get('school_id')
        if not school_id:
            return Response({"detail": "school_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        school = get_object_or_404(School, id=school_id)

        photos = request.FILES.getlist('photos')
        if not photos:
            return Response({"detail": "No photos uploaded."}, status=status.HTTP_400_BAD_REQUEST)

        mappings_raw = request.data.get('mappings') or '[]'
        try:
            mappings = json.loads(mappings_raw) if isinstance(mappings_raw, str) else mappings_raw
        except Exception:
            mappings = []
        mapping_by_index = {m.get('index'): m for m in mappings if isinstance(m, dict) and 'index' in m}

        teachers_qs = list(Teacher.objects.filter(school=school).select_related('user'))
        by_id = {t.id: t for t in teachers_qs}
        exact_emp = {(t.employee_id or '').strip().lower(): t for t in teachers_qs if t.employee_id}
        norm_emp = {re.sub(r'[^a-z0-9]', '', (t.employee_id or '').lower()): t for t in teachers_qs if t.employee_id}

        matched_count = 0
        unmatched = []

        for idx, photo_file in enumerate(photos):
            orig_name = photo_file.name or ''
            stem, ext = os.path.splitext(os.path.basename(orig_name))
            ext_lower = ext.lower()
            if ext_lower not in ALLOWED_IMAGE_EXTENSIONS:
                unmatched.append({"filename": orig_name, "reason": "Unsupported image extension."})
                continue
            if photo_file.size and photo_file.size > MAX_UPLOAD_IMAGE_BYTES:
                unmatched.append({"filename": orig_name, "reason": "Exceeds 5MB limit."})
                continue

            photo_file.seek(0)
            raw_bytes = photo_file.read()
            try:
                validate_raster_bytes(raw_bytes)
            except Exception:
                unmatched.append({"filename": orig_name, "reason": "Invalid raster image."})
                continue

            entry = mapping_by_index.get(idx, {})
            teacher_obj = None
            if entry.get('teacher_id'):
                try:
                    teacher_obj = by_id.get(int(entry.get('teacher_id')))
                except (TypeError, ValueError):
                    pass

            lookup = str(entry.get('employee_id') or stem).strip()
            if not teacher_obj and lookup:
                teacher_obj = exact_emp.get(lookup.lower()) or norm_emp.get(re.sub(r'[^a-z0-9]', '', lookup.lower()))

            if not teacher_obj:
                unmatched.append({"filename": orig_name, "reason": f"No teacher matched '{lookup}'."})
                continue

            old_name = teacher_obj.photo.name if teacher_obj.photo else None
            old_storage = teacher_obj.photo.storage if teacher_obj.photo else None
            teacher_obj.photo.save(orig_name, ContentFile(raw_bytes), save=True)
            if old_name and old_name != teacher_obj.photo.name and old_storage:
                try:
                    if old_storage.exists(old_name):
                        old_storage.delete(old_name)
                except Exception:
                    pass
            matched_count += 1

        return Response({
            "message": f"Uploaded photos for {matched_count} teacher(s).",
            "matched_count": matched_count,
            "unmatched_count": len(unmatched),
            "unmatched": unmatched,
        })

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def reset_password(self, request, pk=None):
        teacher = self.get_object()
        user = teacher.user

        raw_username = request.data.get('username')
        raw_password = request.data.get('new_password')

        new_username = raw_username.strip() if isinstance(raw_username, str) else None
        new_password = raw_password.strip() if isinstance(raw_password, str) else ''

        if raw_username is not None and not new_username:
            return Response({"username": ["Username cannot be empty."]}, status=status.HTTP_400_BAD_REQUEST)

        username_changed = bool(new_username and new_username != user.username)
        password_provided = bool(new_password)

        if not username_changed and not password_provided:
            return Response(
                {"error": "Please provide a new username or a new password to update."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if username_changed:
            user.username = validate_teacher_username(new_username, exclude_user_id=user.id)

        if password_provided:
            if len(new_password) < 6:
                return Response(
                    {"new_password": ["Password must be at least 6 characters long."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user.set_password(new_password)
            user.password_encrypted = encrypt_school_password(new_password)

        user.save()
        return Response({
            "message": f"Login credentials updated for {user.get_full_name() or user.username} (@{user.username}).",
            "username": user.username,
            "current_password": decrypt_school_password(getattr(user, 'password_encrypted', '')),
        })

    @action(detail=False, methods=['get'])
    def me(self, request):
        user = request.user
        if hasattr(user, 'teacher_profile'):
            serializer = self.get_serializer(user.teacher_profile)
            return Response(serializer.data)
        return Response({"error": "Teacher profile not found."}, status=status.HTTP_404_NOT_FOUND)
