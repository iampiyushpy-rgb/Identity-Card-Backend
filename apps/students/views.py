import os
import re
import json
import uuid
import datetime
from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404
from .models import Student, StudentSessionHistory
from .serializers import StudentSerializer, SessionChangeSerializer
from apps.schools.models import School
from apps.academics.models import AcademicSession, ClassLevel, Section
from core.permissions import IsSchoolOrTeacher, IsSchoolAdmin, IsSuperAdmin
from core.utils import (
    ALLOWED_IMAGE_EXTENSIONS,
    MAX_UPLOAD_IMAGE_BYTES,
    OptionalResultsSetPagination,
    validate_raster_bytes,
)


class OptionalStudentPagination(OptionalResultsSetPagination):
    page_size = 20
    max_page_size = 5000


class StudentViewSet(viewsets.ModelViewSet):
    serializer_class = StudentSerializer
    pagination_class = OptionalStudentPagination
    permission_classes = [IsSchoolOrTeacher]

    def get_queryset(self):
        user = self.request.user
        qs = Student.objects.select_related(
            'school', 'current_session', 'current_class', 'current_section'
        ).prefetch_related('session_history')

        if user.is_superuser or user.role == 'admin':
            school_id = self.request.query_params.get('school_id')
            if school_id:
                qs = qs.filter(school_id=school_id)
        elif user.role == 'school' and user.school:
            qs = qs.filter(school=user.school)
        elif user.role == 'teacher' and user.school:
            if hasattr(user, 'teacher_profile'):
                assigned_sections = user.teacher_profile.assigned_sections.all()
                assigned_section_ids = list(assigned_sections.values_list('id', flat=True))
                assigned_class_ids = list(assigned_sections.values_list('class_level_id', flat=True))
                qs = qs.filter(school=user.school).filter(
                    Q(current_section_id__in=assigned_section_ids) |
                    Q(current_section__isnull=True, current_class_id__in=assigned_class_ids)
                )
            else:
                return Student.objects.none()
        elif user.school:
            qs = qs.filter(school=user.school)
        else:
            return Student.objects.none()

        class_id = self.request.query_params.get('class_id')
        if class_id and class_id != '__all__':
            if class_id == '__unassigned__':
                qs = qs.filter(current_class__isnull=True)
            elif str(class_id).startswith('class_'):
                target_name = str(class_id)[6:].strip()
                qs = qs.filter(current_class__name__iexact=target_name)
            else:
                cls_obj = ClassLevel.objects.filter(id=class_id).first()
                if cls_obj:
                    qs = qs.filter(Q(current_class_id=class_id) | Q(current_class__name__iexact=cls_obj.name))
                else:
                    qs = qs.filter(current_class_id=class_id)

        section_id = self.request.query_params.get('section_id')
        if section_id:
            qs = qs.filter(current_section_id=section_id)

        session_id = self.request.query_params.get('session_id')
        if session_id:
            qs = qs.filter(current_session_id=session_id)

        card_status = (self.request.query_params.get('id_card_status') or '').strip().lower()
        if card_status:
            if card_status == 'all_approved':
                qs = qs.filter(id_card_status__in=['approved', 'printed', 'delivered', 'completed'])
            elif card_status == 'all_printed':
                qs = qs.filter(id_card_status__in=['printed', 'delivered', 'completed'])
            else:
                qs = qs.filter(id_card_status=card_status)

        search = (self.request.query_params.get('search') or '').strip()
        if search:
            for token in search.split():
                qs = qs.filter(
                    Q(first_name__icontains=token) |
                    Q(last_name__icontains=token) |
                    Q(admission_number__icontains=token) |
                    Q(roll_number__icontains=token) |
                    Q(photo_number__icontains=token) |
                    Q(father_name__icontains=token)
                )

        return qs.order_by('id')

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Aggregate student counts by card status and class level for fast paginated views."""
        user = request.user
        base_qs = Student.objects.all()
        target_school_id = None

        if user.is_superuser or user.role == 'admin':
            school_id = request.query_params.get('school_id')
            if school_id:
                target_school_id = school_id
                base_qs = base_qs.filter(school_id=school_id)
        elif user.role == 'school' and user.school:
            target_school_id = user.school_id
            base_qs = base_qs.filter(school=user.school)
        elif user.role == 'teacher' and user.school:
            target_school_id = user.school_id
            if hasattr(user, 'teacher_profile'):
                assigned_sections = user.teacher_profile.assigned_sections.all()
                assigned_section_ids = list(assigned_sections.values_list('id', flat=True))
                assigned_class_ids = list(assigned_sections.values_list('class_level_id', flat=True))
                base_qs = base_qs.filter(school=user.school).filter(
                    Q(current_section_id__in=assigned_section_ids) |
                    Q(current_section__isnull=True, current_class_id__in=assigned_class_ids)
                )
            else:
                base_qs = Student.objects.none()
        elif user.school:
            target_school_id = user.school_id
            base_qs = base_qs.filter(school=user.school)
        else:
            base_qs = Student.objects.none()

        approved_statuses = {'approved', 'printed', 'delivered', 'completed'}
        printed_statuses = {'printed', 'delivered', 'completed'}

        agg_rows = base_qs.values(
            'current_class_id',
            'current_class__name',
            'current_class__order',
            'id_card_status',
        ).annotate(cnt=Count('id'))

        total = 0
        approved = 0
        printed = 0
        unassigned = {'id': '__unassigned__', 'name': 'Unassigned Class', 'order': 99999, 'total': 0, 'approved': 0, 'pending': 0}

        class_map = {}
        if target_school_id:
            for cls in ClassLevel.objects.filter(school_id=target_school_id).order_by('order', 'id'):
                class_map[str(cls.id)] = {
                    'id': cls.id,
                    'name': cls.name,
                    'order': cls.order,
                    'total': 0,
                    'approved': 0,
                    'pending': 0,
                }

        for row in agg_rows:
            cnt = int(row['cnt'] or 0)
            st = (row['id_card_status'] or 'pending').lower()
            is_app = st in approved_statuses
            is_prt = st in printed_statuses

            total += cnt
            if is_app:
                approved += cnt
            if is_prt:
                printed += cnt

            cid = row['current_class_id']
            cname = (row['current_class__name'] or '').strip()
            if cid is None and not cname:
                unassigned['total'] += cnt
                if is_app:
                    unassigned['approved'] += cnt
                else:
                    unassigned['pending'] += cnt
            else:
                key = str(cid) if cid is not None else f'class_{cname}'
                if key not in class_map:
                    class_map[key] = {
                        'id': cid if cid is not None else key,
                        'name': cname or f'Class {cid}',
                        'order': row['current_class__order'] if row['current_class__order'] is not None else 999,
                        'total': 0,
                        'approved': 0,
                        'pending': 0,
                    }
                class_map[key]['total'] += cnt
                if is_app:
                    class_map[key]['approved'] += cnt
                else:
                    class_map[key]['pending'] += cnt

        classes_list = sorted(
            class_map.values(),
            key=lambda c: (c['order'] if c['order'] is not None else 999, -c['total']),
        )

        return Response({
            'total': total,
            'approved': approved,
            'printed': printed,
            'pending': total - approved,
            'classes': classes_list,
            'unassigned': unassigned,
        })

    def create(self, request, *args, **kwargs):
        if request.user.role == 'school' and not request.user.is_superuser:
            return Response(
                {"detail": "School admins cannot add students directly."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().create(request, *args, **kwargs)

    def perform_destroy(self, instance):
        if instance.photo:
            instance.photo.delete(save=False)
        instance.delete()

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def change_session(self, request):
        """Promote or transfer selected students to a new session/class/section."""
        serializer = SessionChangeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        student_ids = serializer.validated_data['student_ids']
        target_session = get_object_or_404(AcademicSession, id=serializer.validated_data['target_session_id'])
        target_class = get_object_or_404(ClassLevel, id=serializer.validated_data['target_class_id'])
        target_section_id = serializer.validated_data.get('target_section_id')
        target_section = get_object_or_404(Section, id=target_section_id) if target_section_id else None

        user = request.user
        school = user.school if hasattr(user, 'school') and user.school else None

        if school and not (user.is_superuser or user.role == 'admin'):
            if (
                target_session.school_id != school.id
                or target_class.school_id != school.id
                or (target_section and target_section.class_level.school_id != school.id)
            ):
                return Response(
                    {"detail": "Target academic session, class, or section does not belong to your school."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        if target_section and target_section.class_level_id != target_class.id:
            return Response(
                {"detail": f"Section '{target_section.name}' does not belong to class '{target_class.name}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        students = self.get_queryset().filter(id__in=student_ids)
        updated_count = 0

        with transaction.atomic():
            for student in students:
                student.current_session = target_session
                student.current_class = target_class
                student.current_section = target_section
                student.id_card_status = 'pending'
                student.save()

                StudentSessionHistory.objects.create(
                    student=student,
                    session=target_session,
                    class_level=target_class,
                    section=target_section,
                    roll_number=student.roll_number
                )
                updated_count += 1

        return Response({
            "message": f"Successfully updated session for {updated_count} students.",
            "updated_count": updated_count
        })

    @action(detail=False, methods=['post'])
    def bulk_status_update(self, request):
        """Update ID card status for multiple students with role enforcement."""
        student_ids = request.data.get('student_ids', [])
        new_status = request.data.get('status', 'printed')
        if new_status not in ['pending', 'approved', 'printed', 'delivered', 'completed']:
            return Response({"error": "Invalid status."}, status=status.HTTP_400_BAD_REQUEST)

        if request.user.role == 'teacher' and new_status in ['printed', 'delivered', 'completed']:
            return Response(
                {"detail": "Teachers can only mark ID cards as Pending or Approved."},
                status=status.HTTP_403_FORBIDDEN,
            )

        students = self.get_queryset().filter(id__in=student_ids)
        count = students.update(id_card_status=new_status)
        return Response({"message": f"Updated {count} student ID card statuses to '{new_status}'."})

    @action(detail=False, methods=['post'], permission_classes=[IsSuperAdmin])
    def bulk_import(self, request):
        """
        Bulk import students from Excel / JSON rows (Super Admin only).
        Automatically groups classes, creates missing classes/sections, preserves existing card statuses,
        matches roll numbers scoped to class + section, and safely updates session history.
        """
        user = request.user
        school_id = request.data.get('school_id')

        if user.is_superuser or user.role == 'admin':
            if not school_id:
                return Response({"detail": "school_id is required for admin import."}, status=status.HTTP_400_BAD_REQUEST)
            school = get_object_or_404(School, id=school_id)
        else:
            return Response({"detail": "Only Super Admins can bulk import students."}, status=status.HTTP_403_FORBIDDEN)

        students_data = request.data.get('students', [])
        if not students_data or not isinstance(students_data, list):
            return Response({"detail": "Invalid or empty students list provided."}, status=status.HTTP_400_BAD_REQUEST)

        active_session = AcademicSession.objects.filter(school=school, is_active=True).first()
        if not active_session:
            active_session = AcademicSession.objects.filter(school=school).first()
            if not active_session:
                active_session = AcademicSession.objects.create(
                    school=school,
                    name="2025-2026",
                    is_active=True
                )

        existing_classes = {c.name.strip().lower(): c for c in ClassLevel.objects.filter(school=school)}
        existing_sections = {(s.class_level_id, s.name.strip().lower()): s for s in Section.objects.filter(school=school)}

        classes_created_count = 0
        sections_created_count = 0
        students_imported_count = 0
        students_updated_count = 0
        all_extra_fields_detected = set()
        classes_affected = set()
        processed_student_ids = set()
        duplicate_admission_rows = []

        placeholder_tokens = {'-', '--', '---', 'na', 'n/a', 'none', 'null', 'nil'}
        adm_placeholder_tokens = placeholder_tokens | {'auto', 'auto-assign', 'auto assign'}

        def clean_text(val, empty_tokens=placeholder_tokens):
            text = re.sub(r'\s+', ' ', str(val if val is not None else '')).strip()
            if not text or text.lower() in empty_tokens:
                return ''
            return text

        def names_match(student_obj, fname, lname):
            return (
                (student_obj.first_name or '').strip().lower() == fname.lower()
                and (student_obj.last_name or '').strip().lower() == lname.lower()
            )

        def identity_compatible(student_obj, roll_val, father_val, dob_val):
            stu_roll = (student_obj.roll_number or '').strip()
            if stu_roll and roll_val and stu_roll.lower() != roll_val.lower():
                return False
            stu_father = (student_obj.father_name or '').strip()
            if stu_father and father_val and stu_father.lower() != father_val.lower():
                return False
            if student_obj.dob and dob_val and student_obj.dob != dob_val:
                return False
            return True

        def parse_class_order(name):
            digits = re.findall(r'\d+', str(name))
            if digits:
                return int(digits[0])
            name_lower = str(name).lower()
            if 'nur' in name_lower or 'pg' in name_lower:
                return 0
            if 'lkg' in name_lower or 'kg1' in name_lower:
                return 1
            if 'ukg' in name_lower or 'kg2' in name_lower:
                return 2
            return len(existing_classes) + 1

        def normalize_item_dict(raw_item):
            normalized = {}
            for k, v in (raw_item or {}).items():
                normalized[k] = v
                norm_k = re.sub(r"['’._\-/:()]+", ' ', str(k or '')).lower()
                norm_k = re.sub(r'\s+', ' ', norm_k).strip()
                if norm_k and norm_k not in normalized:
                    normalized[norm_k] = v
            return normalized

        standard_keys = {
            'class_name', 'class', 'grade', 'standard', 'std',
            'section_name', 'section', 'sec',
            'first_name', 'last_name', 'full_name', 'name', 'student_name', 'student',
            'admission_number', 'admission_no', 'adm_no', 'adm no', 'admission', 'reg no', 'registration no', 'student id',
            'roll_number', 'roll_no', 'roll', 'roll no', 'r no',
            'gender', 'sex',
            'dob', 'd o b', 'date_of_birth', 'date of birth', 'birth date', 'birthdate',
            'blood_group', 'blood', 'blood group', 'b g', 'b group',
            'father_name', 'father name', 'fathers name', 'father s name', 'father', 'f name', 'fname', 'guardian', 'guardian name',
            'mother_name', 'mother name', 'mothers name', 'mother s name', 'mother', 'm name', 'mname',
            'emergency_contact', 'emergency phone', 'emergency contact', 'phone', 'mobile', 'contact',
            'mob no', 'mob number', 'mobno', 'mobile no', 'mobile number', 'phone no', 'phone number',
            'contact no', 'contact number', 'whatsapp', 'whatsapp no', 'mob', 'tel',
            'address', 'addr', 'residential address', 'permanent address', 'present address', 'home address', 'full address', 'village', 'vill',
            'extra_fields', 'id', 'photo',
            'photo_number', 'photo_no', 'photo no', 'photo number', 'photo id', 'image no', 'img no', 'pic no'
        }

        with transaction.atomic():
            for idx, raw_item in enumerate(students_data):
                item = normalize_item_dict(raw_item)
                raw_class_name = clean_text(
                    item.get('class_name') or item.get('class') or item.get('grade'),
                    empty_tokens=placeholder_tokens | {'unassigned', 'unassigned class'},
                )

                class_obj = None
                section_obj = None
                if raw_class_name:
                    class_key = raw_class_name.lower()
                    class_obj = existing_classes.get(class_key)
                    if not class_obj:
                        order = parse_class_order(raw_class_name)
                        class_obj = ClassLevel.objects.create(
                            school=school,
                            name=raw_class_name,
                            order=order
                        )
                        existing_classes[class_key] = class_obj
                        classes_created_count += 1

                    classes_affected.add(class_obj.name)

                    raw_section_name = clean_text(
                        item.get('section_name') or item.get('section') or item.get('sec')
                    ).upper() or 'A'

                    section_key = (class_obj.id, raw_section_name.lower())
                    section_obj = existing_sections.get(section_key)
                    if not section_obj:
                        section_obj = Section.objects.create(
                            school=school,
                            class_level=class_obj,
                            name=raw_section_name
                        )
                        existing_sections[section_key] = section_obj
                        sections_created_count += 1

                first_name = clean_text(item.get('first_name'))[:100]
                last_name = clean_text(item.get('last_name'))[:100]
                full_name = clean_text(item.get('full_name') or item.get('name') or item.get('student_name'))

                if not first_name and full_name:
                    parts = full_name.split(None, 1)
                    first_name = parts[0][:100]
                    last_name = (parts[1] if len(parts) > 1 else '')[:100]
                elif not first_name:
                    first_name = f"Student {idx + 1}"

                roll_no = (clean_text(
                    item.get('roll_number') or item.get('roll_no') or item.get('roll') or item.get('roll no') or item.get('roll no.')
                )[:20]) or None
                adm_no = clean_text(
                    item.get('admission_number') or item.get('admission_no') or item.get('adm_no') or item.get('adm no'),
                    empty_tokens=adm_placeholder_tokens,
                )[:50]

                gender_raw = str(item.get('gender') or item.get('sex') or 'Male').strip().lower()
                if gender_raw in ['f', 'female', 'girl', 'woman']:
                    gender = 'Female'
                elif gender_raw in ['m', 'male', 'boy', 'man']:
                    gender = 'Male'
                else:
                    gender = 'Other'

                dob = None
                raw_dob = item.get('dob') or item.get('d o b') or item.get('date_of_birth') or item.get('date of birth') or item.get('birth date') or item.get('birthdate')
                if raw_dob:
                    if isinstance(raw_dob, (datetime.date, datetime.datetime)):
                        dob = raw_dob.date() if isinstance(raw_dob, datetime.datetime) else raw_dob
                    elif isinstance(raw_dob, (int, float)) and 1000 < raw_dob < 100000:
                        dob = (datetime.datetime(1899, 12, 30) + datetime.timedelta(days=int(raw_dob))).date()
                    elif isinstance(raw_dob, str):
                        dob_str = raw_dob.strip()
                        if dob_str.isdigit() and 1000 < int(dob_str) < 100000:
                            dob = (datetime.datetime(1899, 12, 30) + datetime.timedelta(days=int(dob_str))).date()
                        else:
                            for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%d/%m/%y', '%d-%m-%y', '%d.%m.%y', '%m/%d/%Y', '%Y/%m/%d', '%d %b %Y', '%d-%b-%Y'):
                                try:
                                    dob = datetime.datetime.strptime(dob_str, fmt).date()
                                    break
                                except ValueError:
                                    pass

                blood_group = (clean_text(item.get('blood_group') or item.get('blood') or item.get('blood group') or item.get('b g') or item.get('b group')).upper()[:10]) or None
                father_name = (clean_text(item.get('father_name') or item.get('father name') or item.get('fathers name') or item.get('father s name') or item.get('father') or item.get('f name') or item.get('fname') or item.get('guardian name') or item.get('guardian'))[:150]) or None
                mother_name = (clean_text(item.get('mother_name') or item.get('mother name') or item.get('mothers name') or item.get('mother s name') or item.get('mother') or item.get('m name') or item.get('mname'))[:150]) or None
                emergency_contact = (clean_text(item.get('emergency_contact') or item.get('emergency phone') or item.get('emergency contact') or item.get('phone') or item.get('mobile') or item.get('contact') or item.get('mob no') or item.get('mob number') or item.get('mobno') or item.get('mobile no') or item.get('mobile number') or item.get('phone no') or item.get('phone number') or item.get('contact no') or item.get('contact number') or item.get('whatsapp no') or item.get('whatsapp') or item.get('mob') or item.get('tel'))[:20]) or None
                address = clean_text(item.get('address') or item.get('addr') or item.get('residential address') or item.get('permanent address') or item.get('present address') or item.get('home address') or item.get('full address') or item.get('village') or item.get('vill')) or None
                photo_number = (clean_text(item.get('photo_number') or item.get('photo no') or item.get('photo number') or item.get('photo id') or item.get('image no') or item.get('img no') or item.get('pic no'))[:50]) or None
                if not photo_number:
                    raw_photo_val = clean_text(item.get('photo'))
                    if raw_photo_val and not raw_photo_val.lower().startswith(('http://', 'https://', 'data:', '/media/')):
                        photo_number = raw_photo_val[:50]

                existing_student = None
                if adm_no:
                    existing_student = Student.objects.filter(school=school, admission_number=adm_no).first()
                    if existing_student and existing_student.id in processed_student_ids:
                        duplicate_admission_rows.append({
                            "row": idx + 1,
                            "admission_number": adm_no,
                            "student_name": f"{first_name} {last_name}".strip(),
                        })
                else:
                    # Only match pre-existing records not yet touched in this batch, and require
                    # compatible identity so distinct students sharing a roll number or name are never overwritten.
                    if roll_no:
                        roll_candidates = Student.objects.filter(
                            school=school,
                            current_class=class_obj,
                            current_section=section_obj,
                            roll_number=roll_no,
                        ).exclude(id__in=processed_student_ids)
                        for cand in roll_candidates:
                            if names_match(cand, first_name, last_name) and identity_compatible(cand, roll_no, father_name, dob):
                                existing_student = cand
                                break
                    if not existing_student and first_name:
                        name_candidates = list(
                            Student.objects.filter(
                                school=school,
                                current_class=class_obj,
                                current_section=section_obj,
                                first_name__iexact=first_name,
                                last_name__iexact=last_name,
                            ).exclude(id__in=processed_student_ids)[:2]
                        )
                        if len(name_candidates) == 1 and identity_compatible(name_candidates[0], roll_no, father_name, dob):
                            existing_student = name_candidates[0]
                    # Cross-class match when a student's class changed or became unassigned (e.g. photo_number or father_name)
                    if not existing_student and photo_number:
                        photo_candidates = list(
                            Student.objects.filter(
                                school=school,
                                photo_number__iexact=photo_number,
                            ).exclude(id__in=processed_student_ids)[:5]
                        )
                        for cand in photo_candidates:
                            if names_match(cand, first_name, last_name) and identity_compatible(cand, roll_no, father_name, dob):
                                existing_student = cand
                                break
                    if not existing_student and first_name and father_name:
                        cross_candidates = list(
                            Student.objects.filter(
                                school=school,
                                first_name__iexact=first_name,
                                last_name__iexact=last_name,
                                father_name__iexact=father_name,
                            ).exclude(id__in=processed_student_ids)[:2]
                        )
                        if len(cross_candidates) == 1 and identity_compatible(cross_candidates[0], roll_no, father_name, dob):
                            existing_student = cross_candidates[0]

                if existing_student:
                    adm_no = existing_student.admission_number
                elif not adm_no:
                    safe_code = re.sub(r'[^A-Za-z0-9_-]', '', (school.code or 'SCH'))[:12] or 'SCH'
                    adm_prefix = f"ADM-{safe_code}-{active_session.name[:4]}"
                    class_tag = f"{class_obj.id:02d}" if class_obj else "00"
                    adm_no = f"{adm_prefix}-{class_tag}-{idx + 1:04d}"[:50]
                    while Student.objects.filter(school=school, admission_number=adm_no).exists():
                        adm_no = f"{adm_prefix}-{uuid.uuid4().hex[:6].upper()}"[:50]

                incoming_extra = dict(raw_item.get('extra_fields') or {})
                for k, v in (raw_item or {}).items():
                    raw_k = str(k).strip()
                    norm_k = re.sub(r"['’._\-/:()]+", ' ', raw_k).lower()
                    norm_k = re.sub(r'\s+', ' ', norm_k).strip()
                    if raw_k.lower() not in standard_keys and norm_k not in standard_keys and v is not None and str(v).strip() != '':
                        incoming_extra[raw_k] = str(v).strip()

                merged_extra = dict(existing_student.extra_fields or {}) if existing_student else {}
                merged_extra.update(incoming_extra)
                for ek in merged_extra.keys():
                    all_extra_fields_detected.add(ek)

                preserved_status = existing_student.id_card_status if existing_student else 'pending'

                student_obj, created = Student.objects.update_or_create(
                    school=school,
                    admission_number=adm_no,
                    defaults={
                        'roll_number': roll_no if roll_no is not None else (existing_student.roll_number if existing_student else None),
                        'first_name': first_name,
                        'last_name': last_name,
                        'gender': gender,
                        'dob': dob if dob is not None else (existing_student.dob if existing_student else None),
                        'blood_group': blood_group if blood_group is not None else (existing_student.blood_group if existing_student else None),
                        'father_name': father_name if father_name is not None else (existing_student.father_name if existing_student else None),
                        'mother_name': mother_name if mother_name is not None else (existing_student.mother_name if existing_student else None),
                        'emergency_contact': emergency_contact if emergency_contact is not None else (existing_student.emergency_contact if existing_student else None),
                        'address': address if address is not None else (existing_student.address if existing_student else None),
                        'photo_number': photo_number if photo_number is not None else (existing_student.photo_number if existing_student else None),
                        'current_session': active_session,
                        'current_class': class_obj,
                        'current_section': section_obj,
                        'extra_fields': merged_extra,
                        'id_card_status': preserved_status,
                        'is_active': True,
                    }
                )

                if class_obj is not None:
                    history_entry = (
                        StudentSessionHistory.objects.filter(student=student_obj, session=active_session)
                        .order_by('-created_at')
                        .first()
                    )
                    if history_entry:
                        history_entry.class_level = class_obj
                        history_entry.section = section_obj
                        history_entry.roll_number = roll_no
                        history_entry.save(update_fields=['class_level', 'section', 'roll_number'])
                    else:
                        StudentSessionHistory.objects.create(
                            student=student_obj,
                            session=active_session,
                            class_level=class_obj,
                            section=section_obj,
                            roll_number=roll_no,
                        )

                if created:
                    students_imported_count += 1
                else:
                    students_updated_count += 1
                processed_student_ids.add(student_obj.id)

        warnings = []
        if duplicate_admission_rows:
            dup_summary = ", ".join(
                f"Row {d['row']} ({d['student_name']} - {d['admission_number']})"
                for d in duplicate_admission_rows[:5]
            )
            extra_count = len(duplicate_admission_rows) - 5
            suffix = f" (+{extra_count} more)" if extra_count > 0 else ""
            warnings.append(
                f"{len(duplicate_admission_rows)} row(s) shared a duplicate Admission No. within this file and were merged: {dup_summary}{suffix}."
            )

        return Response({
            "success": True,
            "message": f"Successfully processed {len(students_data)} students ({students_imported_count} new, {students_updated_count} updated).",
            "total_processed": len(students_data),
            "students_created": students_imported_count,
            "students_updated": students_updated_count,
            "unique_students_affected": len(processed_student_ids),
            "duplicate_admission_count": len(duplicate_admission_rows),
            "warnings": warnings,
            "classes_created": classes_created_count,
            "sections_created": sections_created_count,
            "classes_affected": list(classes_affected),
            "extra_fields_detected": list(all_extra_fields_detected),
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], permission_classes=[IsSuperAdmin])
    def bulk_photo_import(self, request):
        """
        Bulk upload validated student raster photos and match them to students by photo_number
        or explicit student_id mapping (Super Admin only).
        """
        user = request.user
        school_id = request.data.get('school_id')

        if user.is_superuser or user.role == 'admin':
            if not school_id:
                return Response({"detail": "school_id is required for admin photo import."}, status=status.HTTP_400_BAD_REQUEST)
            school = get_object_or_404(School, id=school_id)
        else:
            return Response({"detail": "Only Super Admins can bulk import student photos."}, status=status.HTTP_403_FORBIDDEN)

        photos = request.FILES.getlist('photos')
        if not photos:
            return Response({"detail": "No image files were provided."}, status=status.HTTP_400_BAD_REQUEST)

        mapping_by_index = {}
        raw_mappings = request.data.get('mappings')
        if raw_mappings:
            try:
                parsed = json.loads(raw_mappings) if isinstance(raw_mappings, str) else raw_mappings
                if isinstance(parsed, list):
                    for entry in parsed:
                        if isinstance(entry, dict) and 'index' in entry:
                            mapping_by_index[int(entry['index'])] = entry
            except (ValueError, TypeError):
                return Response({"detail": "Invalid mappings payload."}, status=status.HTTP_400_BAD_REQUEST)

        def normalize_code(val):
            return re.sub(r'[^a-z0-9]', '', str(val or '').strip().lower())

        school_students = list(
            Student.objects.filter(school=school).select_related('current_class', 'current_section')
        )
        students_by_id = {s.id: s for s in school_students}

        exact_map = {}
        norm_map = {}
        for s in school_students:
            pn = (s.photo_number or '').strip()
            if not pn:
                continue
            exact_key = pn.lower()
            exact_map.setdefault(exact_key, []).append(s)
            norm_key = normalize_code(pn)
            if norm_key:
                norm_map.setdefault(norm_key, []).append(s)

        matched_results = []
        unmatched_results = []
        updated_student_ids = set()

        for idx, photo_file in enumerate(photos):
            orig_name = photo_file.name or ''
            stem, ext = os.path.splitext(os.path.basename(orig_name))
            ext_lower = ext.lower()

            if ext_lower not in ALLOWED_IMAGE_EXTENSIONS:
                unmatched_results.append({
                    "filename": orig_name,
                    "photo_number": stem.strip(),
                    "reason": f"Unsupported file extension '{ext_lower or 'none'}'. Allowed: JPG, PNG, WEBP, GIF, BMP.",
                })
                continue

            if photo_file.size and photo_file.size > MAX_UPLOAD_IMAGE_BYTES:
                unmatched_results.append({
                    "filename": orig_name,
                    "photo_number": stem.strip(),
                    "reason": "Image exceeds maximum 5MB file size.",
                })
                continue

            photo_file.seek(0)
            raw_bytes = photo_file.read()
            try:
                validate_raster_bytes(raw_bytes)
            except Exception:
                unmatched_results.append({
                    "filename": orig_name,
                    "photo_number": stem.strip(),
                    "reason": "File contents are not a valid raster image.",
                })
                continue

            entry = mapping_by_index.get(idx, {})
            explicit_student_id = entry.get('student_id')
            lookup_pn = str(entry.get('photo_number') or stem).strip()

            targets = []
            if explicit_student_id:
                try:
                    student_obj = students_by_id.get(int(explicit_student_id))
                    if student_obj:
                        targets = [student_obj]
                except (ValueError, TypeError):
                    pass

            if not targets and lookup_pn:
                targets = exact_map.get(lookup_pn.lower(), [])
                if not targets:
                    norm_lookup = normalize_code(lookup_pn)
                    if norm_lookup:
                        targets = norm_map.get(norm_lookup, [])

            if not targets:
                unmatched_results.append({
                    "filename": orig_name,
                    "photo_number": lookup_pn,
                    "reason": f"No student matched Photo No. '{lookup_pn}'.",
                })
                continue

            save_name = os.path.basename(orig_name) or f"photo_{idx}{ext_lower}"

            for student_obj in targets:
                if student_obj.photo:
                    try:
                        student_obj.photo.delete(save=False)
                    except Exception:
                        pass
                student_obj.photo.save(save_name, ContentFile(raw_bytes), save=True)
                updated_student_ids.add(student_obj.id)
                matched_results.append({
                    "filename": orig_name,
                    "photo_number": student_obj.photo_number or lookup_pn,
                    "student_id": student_obj.id,
                    "student_name": student_obj.full_name,
                    "admission_number": student_obj.admission_number,
                    "photo_url": request.build_absolute_uri(student_obj.photo.url) if student_obj.photo else None,
                })

        return Response({
            "success": True,
            "message": f"Updated profile photos for {len(updated_student_ids)} student(s).",
            "updated_count": len(updated_student_ids),
            "matched_count": len(matched_results),
            "unmatched_count": len(unmatched_results),
            "matched": matched_results,
            "unmatched": unmatched_results,
        }, status=status.HTTP_200_OK)
