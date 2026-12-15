from io import BytesIO
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image, ImageDraw
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.idcards.models import IDCardTemplate
from apps.schools.models import School


class IDCardTemplateUploadTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_superuser(
            username='admin_tpl',
            email='admin_tpl@example.com',
            password='password123',
        )
        self.school = School.objects.create(name='Sardar Patel High School', code='SPH001')
        self.school_admin = User.objects.create_user(
            username='school_tpl',
            password='password123',
            role='school',
            school=self.school,
        )
        self.teacher = User.objects.create_user(
            username='teacher_tpl',
            password='password123',
            role='teacher',
            school=self.school,
        )

    def _make_sample_card_png(self):
        img = Image.new('RGB', (420, 640), '#ffffff')
        draw = ImageDraw.Draw(img)
        # Portrait photo frame rectangle
        draw.rectangle([125, 145, 295, 325], outline='#0ea5e9', width=3)
        draw.line([125, 145, 295, 325], fill='#64748b', width=1)
        draw.line([295, 145, 125, 325], fill='#64748b', width=1)
        # Labels mimicking printed Indian school ID cards
        draw.text((35, 360), 'Class -', fill='#7f1d1d')
        draw.text((225, 360), 'Roll No. -', fill='#7f1d1d')
        draw.text((35, 405), 'F.Name -', fill='#7f1d1d')
        draw.text((35, 445), 'D.O.B -', fill='#7f1d1d')
        draw.text((35, 485), 'Mob No. -', fill='#7f1d1d')
        draw.text((35, 525), 'Address -', fill='#7f1d1d')

        buf = BytesIO()
        img.save(buf, format='PNG')
        return SimpleUploadedFile('card_front.png', buf.getvalue(), content_type='image/png')

    def test_detect_fields_raster_png_and_svg(self):
        self.client.force_authenticate(user=self.admin)

        png_upload = self._make_sample_card_png()
        res_png = self.client.post(
            '/api/v1/idcards/templates/detect_fields/',
            {'file': png_upload},
            format='multipart',
        )
        self.assertEqual(res_png.status_code, status.HTTP_200_OK)
        self.assertEqual(res_png.data['fileType'], 'raster')
        self.assertEqual(res_png.data['layout'], 'vertical')
        self.assertIsNotNone(res_png.data['photoBox'])

        svg_bytes = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 340 520">'
            b'<text x="20" y="300">{{full_name}}</text></svg>'
        )
        svg_upload = SimpleUploadedFile('card_front.svg', svg_bytes, content_type='image/svg+xml')
        res_svg = self.client.post(
            '/api/v1/idcards/templates/detect_fields/',
            {'file': svg_upload},
            format='multipart',
        )
        self.assertEqual(res_svg.status_code, status.HTTP_200_OK)
        self.assertEqual(res_svg.data['fileType'], 'svg')
        self.assertEqual(res_svg.data['layout'], 'vertical')
        self.assertIn('{{full_name}}', res_svg.data['svgContent'])

    def test_create_update_and_clear_school_template_and_permissions(self):
        self.client.force_authenticate(user=self.school_admin)
        png_upload = self._make_sample_card_png()
        mappings = '{"front": {"aspectRatio": 0.656, "photoBox": {"xPct": 30, "yPct": 22, "widthPct": 40, "heightPct": 28}, "fields": [{"id": "f1", "fieldKey": "class_section", "label": "Class", "xPct": 24, "yPct": 56, "fontSizePct": 3.0}]}, "back": {"fields": []}}'

        create_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'name': 'Sardar Patel Template',
                'layout': 'vertical',
                'is_default': 'true',
                'front_template': png_upload,
                'field_mappings': mappings,
            },
            format='multipart',
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED, create_res.data)
        tpl_id = create_res.data['id']
        tpl = IDCardTemplate.objects.get(id=tpl_id)
        self.assertEqual(tpl.school_id, self.school.id)
        self.assertTrue(bool(tpl.front_template))
        self.assertEqual(tpl.field_mappings['front']['fields'][0]['fieldKey'], 'class_section')

        # Teacher can read their school template, cannot upload or detect
        self.client.force_authenticate(user=self.teacher)
        list_res = self.client.get(f'/api/v1/idcards/templates/?school_id={self.school.id}')
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        rows = list_res.data['results'] if isinstance(list_res.data, dict) else list_res.data
        school_tpl_ids = [t['id'] for t in rows if t['school'] == self.school.id]
        self.assertEqual(school_tpl_ids, [tpl_id])
        forbidden_res = self.client.post('/api/v1/idcards/templates/detect_fields/', {}, format='multipart')
        self.assertEqual(forbidden_res.status_code, status.HTTP_403_FORBIDDEN)

        # School admin can clear uploaded front template
        self.client.force_authenticate(user=self.school_admin)
        patch_res = self.client.patch(
            f'/api/v1/idcards/templates/{tpl_id}/',
            {'clear_front_template': 'true'},
            format='multipart',
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        tpl.refresh_from_db()
        self.assertFalse(bool(tpl.front_template))


class IDCardHardeningTests(TestCase):
    def setUp(self):
        from apps.academics.models import AcademicSession
        self.client = APIClient()
        self.super_admin = User.objects.create_user(
            username='idc_super',
            password='password123',
            role='admin',
        )
        self.school_a = School.objects.create(name='ID School A', code='IDC01', status='active')
        self.school_b = School.objects.create(name='ID School B', code='IDC02', status='active')
        self.school_a_admin = User.objects.create_user(
            username='idc_admin_a',
            password='password123',
            role='school',
            school=self.school_a,
        )
        self.session_a = AcademicSession.objects.create(
            school=self.school_a,
            name='2025-2026',
            is_active=True,
        )

    def test_school_admin_cannot_set_cross_school_id_and_svg_is_sanitized(self):
        self.client.force_authenticate(user=self.school_a_admin)

        # Cross-school school_id rejected (prevents IDOR)
        bad_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'name': 'IDOR Template',
                'school_id': self.school_b.id,
            },
            format='json',
        )
        self.assertEqual(bad_res.status_code, status.HTTP_403_FORBIDDEN)

        # Unsafe SVG payload strips script/foreignObject/onload/javascript href
        unsafe_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300" onload="alert(1)">'
            '<script>alert("xss")</script>'
            '<foreignObject><body><iframe src="https://evil.test"/></body></foreignObject>'
            '<a href="javascript:alert(1)"><text x="10" y="30">{{full_name}}</text></a>'
            '</svg>'
        )
        svg_file = SimpleUploadedFile('evil.svg', unsafe_svg.encode('utf-8'), content_type='image/svg+xml')
        ok_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'name': 'Sanitized Template',
                'front_template': svg_file,
                'front_svg_content': unsafe_svg,
            },
            format='multipart',
        )
        self.assertEqual(ok_res.status_code, status.HTTP_201_CREATED)
        saved_svg = ok_res.data.get('front_svg_content', '')
        self.assertNotIn('<script', saved_svg.lower())
        self.assertNotIn('foreignobject', saved_svg.lower())
        self.assertNotIn('onload', saved_svg.lower())
        self.assertNotIn('javascript:', saved_svg.lower())

    def test_super_admin_can_create_batch_with_explicit_school(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.post(
            '/api/v1/idcards/batches/',
            {
                'school': self.school_a.id,
                'session': self.session_a.id,
                'total_cards': 10,
                'status': 'generated',
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

    def test_sample_templates_persist_globally_and_apply_to_school(self):
        from io import BytesIO
        from PIL import Image

        img = Image.new('RGB', (340, 520), '#2563eb')
        buf = BytesIO()
        img.save(buf, format='PNG')
        sample_upload = SimpleUploadedFile('blue_sample.png', buf.getvalue(), content_type='image/png')

        # Upload sample template as school admin or super admin -> saved globally (school=None, is_sample=True)
        self.client.force_authenticate(user=self.school_a_admin)
        sample_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'name': 'Blue Sample',
                'layout': 'vertical',
                'is_sample': 'true',
                'is_default': 'true',
                'front_template': sample_upload,
                'field_mappings': '{"front": {"aspectRatio": 0.6538, "fields": []}, "back": {"fields": []}}',
            },
            format='multipart',
        )
        self.assertEqual(sample_res.status_code, status.HTTP_201_CREATED, sample_res.data)
        self.assertIsNone(sample_res.data['school'])
        self.assertTrue(sample_res.data['is_sample'])
        self.assertFalse(sample_res.data['is_default'])
        sample_id = sample_res.data['id']

        # Upload a second sample card and apply separate samples to Front and Back
        img_back = Image.new('RGB', (340, 520), '#0f172a')
        buf_back = BytesIO()
        img_back.save(buf_back, format='PNG')
        back_sample_upload = SimpleUploadedFile('dark_back_sample.png', buf_back.getvalue(), content_type='image/png')
        back_sample_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'name': 'Dark Back Sample',
                'layout': 'vertical',
                'is_sample': 'true',
                'front_template': back_sample_upload,
                'field_mappings': '{"front": {"aspectRatio": 0.6538, "fields": []}, "back": {"fields": []}}',
            },
            format='multipart',
        )
        self.assertEqual(back_sample_res.status_code, status.HTTP_201_CREATED, back_sample_res.data)
        back_sample_id = back_sample_res.data['id']

        # Super admin applies Front sample and Back sample to School B
        self.client.force_authenticate(user=self.super_admin)
        apply_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'school_id': self.school_b.id,
                'source_front_template_id': sample_id,
                'source_back_template_id': back_sample_id,
                'name': 'School B Applied',
                'layout': 'vertical',
                'is_default': 'true',
                'field_mappings': '{"front": {"aspectRatio": 0.6538, "fields": []}, "back": {"fields": []}}',
            },
            format='multipart',
        )
        self.assertEqual(apply_res.status_code, status.HTTP_201_CREATED, apply_res.data)
        self.assertEqual(apply_res.data['school'], self.school_b.id)
        self.assertFalse(apply_res.data['is_sample'])
        self.assertTrue(bool(apply_res.data['front_template']))
        self.assertTrue(bool(apply_res.data['back_template']))

        # Cleanup uploaded media files
        for tpl in IDCardTemplate.objects.filter(id__in=[sample_id, back_sample_id, apply_res.data['id']]):
            if tpl.front_template:
                tpl.front_template.delete(save=False)
            if tpl.back_template:
                tpl.back_template.delete(save=False)

    def test_separate_student_and_teacher_templates_per_school(self):
        self.client.force_authenticate(user=self.super_admin)

        def make_png(name, color):
            buf = BytesIO()
            Image.new('RGB', (340, 520), color).save(buf, format='PNG')
            return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

        stu_png = make_png('stu_front.png', '#1d4ed8')
        stu_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'school_id': self.school_a.id,
                'name': 'Student Default',
                'target_type': 'student',
                'layout': 'vertical',
                'is_default': 'true',
                'front_template': stu_png,
                'field_mappings': '{"front": {"aspectRatio": 0.6538, "fields": []}, "back": {"fields": []}}',
            },
            format='multipart',
        )
        self.assertEqual(stu_res.status_code, status.HTTP_201_CREATED, stu_res.data)

        tch_png = make_png('tch_front.png', '#047857')
        tch_res = self.client.post(
            '/api/v1/idcards/templates/',
            {
                'school_id': self.school_a.id,
                'name': 'Teacher Default',
                'target_type': 'teacher',
                'layout': 'vertical',
                'is_default': 'true',
                'front_template': tch_png,
                'field_mappings': '{"front": {"aspectRatio": 0.6538, "fields": []}, "back": {"fields": []}}',
            },
            format='multipart',
        )
        self.assertEqual(tch_res.status_code, status.HTTP_201_CREATED, tch_res.data)

        # Student template must remain is_default=True when Teacher template is saved
        stu_tpl = IDCardTemplate.objects.get(id=stu_res.data['id'])
        tch_tpl = IDCardTemplate.objects.get(id=tch_res.data['id'])
        self.assertTrue(stu_tpl.is_default)
        self.assertTrue(tch_tpl.is_default)
        self.assertEqual(stu_tpl.target_type, 'student')
        self.assertEqual(tch_tpl.target_type, 'teacher')

        tch_list = self.client.get(f'/api/v1/idcards/templates/?school_id={self.school_a.id}&target_type=teacher&no_page=true')
        self.assertEqual(tch_list.status_code, status.HTTP_200_OK)
        ids = {t['id'] for t in tch_list.data}
        self.assertIn(tch_tpl.id, ids)
        self.assertNotIn(stu_tpl.id, ids)

        for tpl in (stu_tpl, tch_tpl):
            if tpl.front_template:
                tpl.front_template.delete(save=False)
