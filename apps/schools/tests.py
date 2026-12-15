from io import BytesIO
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.schools.models import School

User = get_user_model()


class SchoolHardeningTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.super_admin = User.objects.create_user(
            username='superadmin',
            email='super@techravisha.com',
            password='password123',
            role='admin',
        )
        self.school = School.objects.create(
            name='Alpha Academy',
            code='SCH001',
            email='alpha@school.edu',
            status='active',
        )
        self.school_admin = User.objects.create_user(
            username='alpha_admin',
            email='admin@alpha.edu',
            password='password123',
            role='school',
            school=self.school,
        )

    def test_duplicate_admin_username_rolls_back_school_creation(self):
        self.client.force_authenticate(user=self.super_admin)
        initial_count = School.objects.count()
        response = self.client.post(
            '/api/v1/schools/',
            {
                'name': 'Rollback High',
                'email': 'rollback@school.edu',
                'admin_username': 'alpha_admin',  # already taken
                'admin_password': 'password123',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(School.objects.count(), initial_count)

    def test_school_response_omits_raw_password_and_stats_succeeds(self):
        self.client.force_authenticate(user=self.super_admin)
        detail = self.client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertNotIn('raw_password', detail.data.get('admin_user', {}))

        stats_res = self.client.get('/api/v1/schools/stats/')
        self.assertEqual(stats_res.status_code, status.HTTP_200_OK)
        self.assertEqual(stats_res.data['total_schools'], 1)
        self.assertEqual(stats_res.data['active_schools'], 1)

    def test_suspended_school_blocks_login_and_existing_session(self):
        self.client.force_authenticate(user=self.super_admin)
        toggle_res = self.client.post(f'/api/v1/schools/{self.school.id}/toggle_status/')
        self.assertEqual(toggle_res.status_code, status.HTTP_200_OK)
        self.school.refresh_from_db()
        self.assertEqual(self.school.status, 'inactive')

        # Existing authenticated school admin cannot access protected endpoints
        school_client = APIClient()
        school_client.force_authenticate(user=self.school_admin)
        stu_res = school_client.get('/api/v1/students/')
        self.assertEqual(stu_res.status_code, status.HTTP_403_FORBIDDEN)

        # Fresh login is also blocked
        anon_client = APIClient()
        login_res = anon_client.post(
            '/api/v1/auth/login/',
            {'username': 'alpha_admin', 'password': 'password123'},
            format='json',
        )
        self.assertIn(login_res.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_401_UNAUTHORIZED))

    def test_website_scheme_normalized_and_invalid_logo_rejected(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.patch(
            f'/api/v1/schools/{self.school.id}/',
            {'website': 'alpha.edu.in'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['website'], 'https://alpha.edu.in')

        fake_logo = SimpleUploadedFile('logo.png', b'not-a-valid-png', content_type='image/png')
        bad_logo_res = self.client.patch(
            f'/api/v1/schools/{self.school.id}/',
            {'logo': fake_logo},
            format='multipart',
        )
        self.assertEqual(bad_logo_res.status_code, status.HTTP_400_BAD_REQUEST)

        buf = BytesIO()
        Image.new('RGB', (32, 32), color='navy').save(buf, format='PNG')
        valid_logo = SimpleUploadedFile('logo.png', buf.getvalue(), content_type='image/png')
        ok_logo_res = self.client.patch(
            f'/api/v1/schools/{self.school.id}/',
            {'logo': valid_logo},
            format='multipart',
        )
        self.assertEqual(ok_logo_res.status_code, status.HTTP_200_OK)

    def test_delete_school_cascades_all_related_data_and_media_leaving_other_schools_intact(self):
        import os
        import tempfile
        from datetime import date
        from decimal import Decimal
        from django.test import override_settings
        from apps.academics.models import AcademicSession, ClassLevel, Section
        from apps.idcards.models import IDCardBatch, IDCardTemplate
        from apps.payments.models import Payment
        from apps.students.models import Student, StudentSessionHistory
        from apps.teachers.models import Teacher

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                def make_png(name):
                    buf = BytesIO()
                    Image.new('RGB', (16, 16), color='blue').save(buf, format='PNG')
                    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

                # Populate School A with full dataset & media
                self.school.logo = make_png('school_a_logo.png')
                self.school.save()

                teacher_a_user = User.objects.create_user(
                    username='teacher_a',
                    first_name='Teacher',
                    last_name='Alpha',
                    password='password123',
                    role='teacher',
                    school=self.school,
                )
                teacher_a = Teacher.objects.create(
                    user=teacher_a_user,
                    school=self.school,
                    employee_id='EMP-A1',
                )
                session_a = AcademicSession.objects.create(school=self.school, name='2025-2026', is_active=True)
                class_a = ClassLevel.objects.create(school=self.school, name='Class 10', order=10)
                section_a = Section.objects.create(school=self.school, class_level=class_a, name='A', teacher=teacher_a)
                student_a = Student.objects.create(
                    school=self.school,
                    admission_number='ADM-A1',
                    first_name='Aarav',
                    current_session=session_a,
                    current_class=class_a,
                    current_section=section_a,
                    photo=make_png('student_a.png'),
                )
                StudentSessionHistory.objects.create(
                    student=student_a,
                    session=session_a,
                    class_level=class_a,
                    section=section_a,
                )
                Payment.objects.create(
                    school=self.school,
                    amount=Decimal('5000.00'),
                    payment_date=date(2026, 2, 1),
                    transaction_id='TXN-DEL-A1',
                    receipt_number='RCPT-DEL-A1',
                    status='completed',
                )
                tpl_a = IDCardTemplate.objects.create(
                    school=self.school,
                    name='Template A',
                    front_template=make_png('tpl_a.png'),
                )
                IDCardBatch.objects.create(
                    school=self.school,
                    template=tpl_a,
                    session=session_a,
                    class_level=class_a,
                    section=section_a,
                    total_cards=1,
                )

                media_paths_a = [
                    self.school.logo.path,
                    student_a.photo.path,
                    tpl_a.front_template.path,
                ]
                for p in media_paths_a:
                    self.assertTrue(os.path.exists(p))

                # Create unrelated School B whose data must remain untouched
                school_b = School.objects.create(name='Beta Academy', code='SCH002', status='active')
                admin_b = User.objects.create_user(
                    username='beta_admin',
                    password='password123',
                    role='school',
                    school=school_b,
                )
                session_b = AcademicSession.objects.create(school=school_b, name='2025-2026', is_active=True)
                class_b = ClassLevel.objects.create(school=school_b, name='Class 9', order=9)
                student_b = Student.objects.create(
                    school=school_b,
                    admission_number='ADM-B1',
                    first_name='Maya',
                    current_session=session_b,
                    current_class=class_b,
                )

                # Non-super-admin roles cannot delete any school
                self.client.force_authenticate(user=self.school_admin)
                self.assertEqual(
                    self.client.delete(f'/api/v1/schools/{self.school.id}/').status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.client.force_authenticate(user=teacher_a_user)
                self.assertEqual(
                    self.client.delete(f'/api/v1/schools/{self.school.id}/').status_code,
                    status.HTTP_403_FORBIDDEN,
                )

                # Super admin deletes School A cleanly (cascading all DB rows + tenant users + media)
                self.client.force_authenticate(user=self.super_admin)
                with self.captureOnCommitCallbacks(execute=True):
                    del_res = self.client.delete(f'/api/v1/schools/{self.school.id}/')
                self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)

                self.assertFalse(School.objects.filter(id=self.school.id).exists())
                self.assertFalse(AcademicSession.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(ClassLevel.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(Section.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(Teacher.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(Student.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(StudentSessionHistory.objects.filter(student_id=student_a.id).exists())
                self.assertFalse(Payment.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(IDCardTemplate.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(IDCardBatch.objects.filter(school_id=self.school.id).exists())
                self.assertFalse(User.objects.filter(id__in=[self.school_admin.id, teacher_a_user.id]).exists())
                self.assertTrue(User.objects.filter(id=self.super_admin.id).exists())

                for p in media_paths_a:
                    self.assertFalse(os.path.exists(p))

                # School B data stays intact
                self.assertTrue(School.objects.filter(id=school_b.id).exists())
                self.assertTrue(User.objects.filter(id=admin_b.id).exists())
                self.assertTrue(Student.objects.filter(id=student_b.id).exists())

    def test_no_default_email_generated_for_school_admin_or_teacher_without_email(self):
        self.client.force_authenticate(user=self.super_admin)

        # Create school with admin credentials and NO email anywhere
        create_res = self.client.post(
            '/api/v1/schools/',
            {
                'name': 'No Email High',
                'admin_username': 'noemail_admin',
                'admin_password': 'password123',
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertIn(create_res.data.get('email'), (None, ''))
        self.assertEqual(create_res.data['admin_user']['email'], '')

        # Also provision admin via update on a school with no admin_email
        plain_school = School.objects.create(name='Plain School', code='PLN01', email=None, status='active')
        patch_res = self.client.patch(
            f'/api/v1/schools/{plain_school.id}/',
            {
                'admin_username': 'plain_admin',
                'admin_password': 'password123',
            },
            format='json',
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data['admin_user']['email'], '')

        # Creating a teacher with no email must also keep email blank
        no_email_admin_user = User.objects.get(username='noemail_admin')
        self.client.force_authenticate(user=no_email_admin_user)
        teacher_res = self.client.post(
            '/api/v1/teachers/',
            {
                'first_name': 'Blank',
                'last_name': 'Email',
            },
            format='json',
        )
        self.assertEqual(teacher_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(teacher_res.data.get('email', ''), '')

    def test_super_admin_can_bulk_reset_school_passwords(self):
        school_b = School.objects.create(name='Beta Academy', code='SCH002', status='active')
        admin_b = User.objects.create_user(
            username='beta_admin',
            password='oldpassword',
            role='school',
            school=school_b,
        )
        school_no_admin = School.objects.create(name='Unconfigured School', code='SCH003', status='active')

        # Non-super-admin cannot bulk reset
        self.client.force_authenticate(user=self.school_admin)
        forbidden_res = self.client.post(
            '/api/v1/schools/bulk_reset_password/',
            {'school_ids': [self.school.id, school_b.id], 'new_password': 'newpass123'},
            format='json',
        )
        self.assertEqual(forbidden_res.status_code, status.HTTP_403_FORBIDDEN)

        # Short password rejected
        self.client.force_authenticate(user=self.super_admin)
        bad_pwd_res = self.client.post(
            '/api/v1/schools/bulk_reset_password/',
            {'school_ids': [self.school.id], 'new_password': '123'},
            format='json',
        )
        self.assertEqual(bad_pwd_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid bulk reset across all schools (skips school without admin)
        res = self.client.post(
            '/api/v1/schools/bulk_reset_password/',
            {
                'school_ids': [self.school.id, school_b.id, school_no_admin.id],
                'new_password': 'ResetPass#2026',
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['updated_count'], 2)
        self.assertEqual(res.data['skipped_count'], 1)
        self.assertEqual(res.data['skipped_schools'][0]['id'], school_no_admin.id)

        self.school_admin.refresh_from_db()
        admin_b.refresh_from_db()
        self.assertTrue(self.school_admin.check_password('ResetPass#2026'))
        self.assertTrue(admin_b.check_password('ResetPass#2026'))
        self.assertFalse(admin_b.check_password('oldpassword'))

    def test_school_card_pricing_and_dynamic_billing_with_advance(self):
        from datetime import date
        from decimal import Decimal
        from apps.payments.models import Payment
        from apps.students.models import Student
        from apps.teachers.models import Teacher

        self.client.force_authenticate(user=self.super_admin)

        # Update both student and teacher card prices
        patch_res = self.client.patch(
            f'/api/v1/schools/{self.school.id}/',
            {'card_price': '40.00', 'teacher_card_price': '60.00'},
            format='json',
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(float(patch_res.data['card_price']), 40.0)
        self.assertEqual(float(patch_res.data['teacher_card_price']), 60.0)

        # Add 2 students and 1 teacher -> total_card_amount = 2*40 + 1*60 = 140
        Student.objects.create(school=self.school, admission_number='S1', first_name='One')
        Student.objects.create(school=self.school, admission_number='S2', first_name='Two')
        t_user = User.objects.create_user(username='bill_t1', password='password123', role='teacher', school=self.school)
        Teacher.objects.create(user=t_user, school=self.school, employee_id='EMP-B1')

        detail_1 = self.client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(detail_1.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_1.data['student_card_total'], 80.0)
        self.assertEqual(detail_1.data['teacher_card_total'], 60.0)
        self.assertEqual(detail_1.data['total_card_amount'], 140.0)
        self.assertEqual(detail_1.data['balance_due'], 140.0)

        # Record advance payment of 50 via QR -> balance_due becomes 90
        Payment.objects.create(
            school=self.school,
            amount=Decimal('50.00'),
            payment_date=date(2026, 3, 1),
            payment_mode='QR',
            payment_type='advance',
            status='completed',
        )
        detail_2 = self.client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(detail_2.data['advance_paid'], 50.0)
        self.assertEqual(detail_2.data['total_paid'], 50.0)
        self.assertEqual(detail_2.data['balance_due'], 90.0)

        # Add 1 more student (+40) -> total_card_amount updates dynamically to 180, balance_due to 130
        Student.objects.create(school=self.school, admission_number='S3', first_name='Three')
        detail_3 = self.client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(detail_3.data['total_card_amount'], 180.0)
        self.assertEqual(detail_3.data['balance_due'], 130.0)

    def test_super_admin_can_view_current_admin_password_safely(self):
        self.client.force_authenticate(user=self.super_admin)

        patch_res = self.client.patch(
            f'/api/v1/schools/{self.school.id}/',
            {'admin_password': 'CurrentPass#99'},
            format='json',
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data['current_admin_password'], 'CurrentPass#99')
        self.assertNotIn('raw_password', patch_res.data.get('admin_user', {}))

        # Non-super-admin (school user) must not receive current_admin_password
        school_client = APIClient()
        school_client.force_authenticate(user=self.school_admin)
        school_res = school_client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(school_res.status_code, status.HTTP_200_OK)
        self.assertEqual(school_res.data.get('current_admin_password'), '')

        # Bulk reset also syncs current_admin_password for Super Admin
        reset_res = self.client.post(
            '/api/v1/schools/bulk_reset_password/',
            {'school_ids': [self.school.id], 'new_password': 'BulkUpdated#45'},
            format='json',
        )
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)
        detail = self.client.get(f'/api/v1/schools/{self.school.id}/')
        self.assertEqual(detail.data['current_admin_password'], 'BulkUpdated#45')

    def test_school_logo_exposed_to_school_admin_and_teacher_on_login_and_me(self):
        import tempfile
        from django.test import override_settings

        teacher_user = User.objects.create_user(
            username='alpha_teacher',
            email='teacher@alpha.edu',
            password='password123',
            role='teacher',
            school=self.school,
        )

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                self.client.force_authenticate(user=self.super_admin)
                buf = BytesIO()
                Image.new('RGB', (40, 40), color='teal').save(buf, format='PNG')
                logo_file = SimpleUploadedFile('alpha_logo.png', buf.getvalue(), content_type='image/png')
                up_res = self.client.patch(
                    f'/api/v1/schools/{self.school.id}/',
                    {'logo': logo_file},
                    format='multipart',
                )
                self.assertEqual(up_res.status_code, status.HTTP_200_OK)
                self.assertTrue(up_res.data['logo'])

                # School admin login & /auth/me/
                anon = APIClient()
                sch_login = anon.post(
                    '/api/v1/auth/login/',
                    {'username': 'alpha_admin', 'password': 'password123'},
                    format='json',
                )
                self.assertEqual(sch_login.status_code, status.HTTP_200_OK)
                self.assertTrue(sch_login.data['user'].get('school_logo'))

                self.school_admin.refresh_from_db()
                sch_client = APIClient()
                sch_client.force_authenticate(user=self.school_admin)
                sch_me = sch_client.get('/api/v1/auth/me/')
                self.assertEqual(sch_me.status_code, status.HTTP_200_OK)
                self.assertTrue(sch_me.data.get('school_logo'))

                # Teacher login & /auth/me/
                tch_login = anon.post(
                    '/api/v1/auth/login/',
                    {'username': 'alpha_teacher', 'password': 'password123'},
                    format='json',
                )
                self.assertEqual(tch_login.status_code, status.HTTP_200_OK)
                self.assertTrue(tch_login.data['user'].get('school_logo'))

                teacher_user.refresh_from_db()
                tch_client = APIClient()
                tch_client.force_authenticate(user=teacher_user)
                tch_me = tch_client.get('/api/v1/auth/me/')
                self.assertEqual(tch_me.status_code, status.HTTP_200_OK)
                self.assertTrue(tch_me.data.get('school_logo'))

                # Clear logo
                clear_res = self.client.patch(
                    f'/api/v1/schools/{self.school.id}/',
                    {'clear_logo': 'true'},
                    format='multipart',
                )
                self.assertEqual(clear_res.status_code, status.HTTP_200_OK)
                self.assertIsNone(clear_res.data.get('logo'))

                teacher_user.refresh_from_db()
                tch_client.force_authenticate(user=teacher_user)
                tch_me_after = tch_client.get('/api/v1/auth/me/')
                self.assertIsNone(tch_me_after.data.get('school_logo'))
