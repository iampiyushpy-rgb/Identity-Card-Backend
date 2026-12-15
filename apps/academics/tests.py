from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import AcademicSession, ClassLevel, Section
from apps.schools.models import School
from apps.teachers.models import Teacher

User = get_user_model()


class AcademicsHardeningTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.super_admin = User.objects.create_user(
            username='acad_super',
            password='password123',
            role='admin',
        )
        self.school_a = School.objects.create(name='School A', code='ACA01', status='active')
        self.school_b = School.objects.create(name='School B', code='ACA02', status='active')
        self.school_a_admin = User.objects.create_user(
            username='acad_admin_a',
            password='password123',
            role='school',
            school=self.school_a,
        )
        self.teacher_b_user = User.objects.create_user(
            username='acad_teacher_b',
            first_name='Cross',
            last_name='Teacher',
            password='password123',
            role='teacher',
            school=self.school_b,
        )
        self.teacher_b = Teacher.objects.create(
            user=self.teacher_b_user,
            school=self.school_b,
            employee_id='EMP-ACA-B1',
        )

    def test_super_admin_creates_session_class_section_and_activates_session(self):
        self.client.force_authenticate(user=self.super_admin)

        ses1_res = self.client.post(
            '/api/v1/academics/sessions/',
            {'school': self.school_a.id, 'name': '2025-2026', 'is_active': True},
            format='json',
        )
        self.assertEqual(ses1_res.status_code, status.HTTP_201_CREATED)

        ses2_res = self.client.post(
            '/api/v1/academics/sessions/',
            {'school_id': self.school_a.id, 'name': '2026-2027', 'is_active': False},
            format='json',
        )
        self.assertEqual(ses2_res.status_code, status.HTTP_201_CREATED)

        cls_res = self.client.post(
            '/api/v1/academics/classes/',
            {'school': self.school_a.id, 'name': 'Class 6', 'order': 6},
            format='json',
        )
        self.assertEqual(cls_res.status_code, status.HTTP_201_CREATED)

        sec_res = self.client.post(
            '/api/v1/academics/sections/',
            {'class_level': cls_res.data['id'], 'name': 'A'},
            format='json',
        )
        self.assertEqual(sec_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Section.objects.get(id=sec_res.data['id']).school_id, self.school_a.id)

        # School admin activates session 2 -> session 1 deactivated atomically
        self.client.force_authenticate(user=self.school_a_admin)
        act_res = self.client.post(f"/api/v1/academics/sessions/{ses2_res.data['id']}/activate/")
        self.assertEqual(act_res.status_code, status.HTTP_200_OK)
        self.assertFalse(AcademicSession.objects.get(id=ses1_res.data['id']).is_active)
        self.assertTrue(AcademicSession.objects.get(id=ses2_res.data['id']).is_active)

    def test_section_partial_patch_rejects_cross_school_teacher_or_class(self):
        cls_a = ClassLevel.objects.create(school=self.school_a, name='Class 7', order=7)
        cls_b = ClassLevel.objects.create(school=self.school_b, name='Class 7', order=7)
        sec_a = Section.objects.create(school=self.school_a, class_level=cls_a, name='A')

        self.client.force_authenticate(user=self.school_a_admin)
        # Assigning teacher from School B via PATCH (without class_level in payload) must fail
        bad_teacher_patch = self.client.patch(
            f'/api/v1/academics/sections/{sec_a.id}/',
            {'teacher': self.teacher_b.id},
            format='json',
        )
        self.assertEqual(bad_teacher_patch.status_code, status.HTTP_400_BAD_REQUEST)

        # Re-pointing class_level to School B via PATCH must also fail
        bad_class_patch = self.client.patch(
            f'/api/v1/academics/sections/{sec_a.id}/',
            {'class_level': cls_b.id},
            format='json',
        )
        self.assertEqual(bad_class_patch.status_code, status.HTTP_400_BAD_REQUEST)
