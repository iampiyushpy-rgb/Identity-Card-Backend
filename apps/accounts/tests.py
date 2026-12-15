from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

User = get_user_model()


class AccountCurrentPasswordTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='vault_admin',
            email='vault@techravisha.com',
            password='InitialPass#1',
            role='admin',
        )

    def test_login_and_reset_password_expose_current_password(self):
        # Login captures and returns current_password
        login_res = self.client.post(
            '/api/v1/auth/login/',
            {'username': 'vault_admin', 'password': 'InitialPass#1'},
            format='json',
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        self.assertEqual(login_res.data['user'].get('current_password'), 'InitialPass#1')

        # /auth/me/ returns saved current_password
        auth_client = APIClient()
        auth_client.force_authenticate(user=self.admin)
        self.admin.refresh_from_db()
        auth_client.force_authenticate(user=self.admin)
        me_res = auth_client.get('/api/v1/auth/me/')
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data.get('current_password'), 'InitialPass#1')

        # Reset password updates hash + current_password
        reset_res = auth_client.post(
            '/api/v1/auth/reset-password/',
            {'new_password': 'UpdatedPass#99'},
            format='json',
        )
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)
        self.assertEqual(reset_res.data.get('current_password'), 'UpdatedPass#99')

        # Login succeeds with the new password
        new_login = self.client.post(
            '/api/v1/auth/login/',
            {'username': 'vault_admin', 'password': 'UpdatedPass#99'},
            format='json',
        )
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)
        self.assertEqual(new_login.data['user'].get('current_password'), 'UpdatedPass#99')

    def test_profile_avatar_display_role_and_site_logo(self):
        import tempfile
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings

        def make_png(name, color):
            buf = BytesIO()
            Image.new('RGB', (40, 40), color).save(buf, format='PNG')
            return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                self.client.force_authenticate(user=self.admin)

                # Update avatar and display_role on /auth/me/
                avatar_file = make_png('admin_pic.png', '#4f46e5')
                me_res = self.client.patch(
                    '/api/v1/auth/me/',
                    {'display_role': 'Managing Director', 'avatar': avatar_file},
                    format='multipart',
                )
                self.assertEqual(me_res.status_code, status.HTTP_200_OK, me_res.data)
                self.assertEqual(me_res.data['display_role'], 'Managing Director')
                self.assertTrue(me_res.data['avatar'])

                # Super Admin updates website logo via /auth/branding/
                logo_file = make_png('site_logo.png', '#00bfa6')
                brand_res = self.client.patch(
                    '/api/v1/auth/branding/',
                    {'site_logo': logo_file},
                    format='multipart',
                )
                self.assertEqual(brand_res.status_code, status.HTTP_200_OK, brand_res.data)
                self.assertTrue(brand_res.data['site_logo'])

                # Public GET /auth/branding/ returns site_logo
                anon = APIClient()
                pub_res = anon.get('/api/v1/auth/branding/')
                self.assertEqual(pub_res.status_code, status.HTTP_200_OK)
                self.assertTrue(pub_res.data['site_logo'])

                # Non-admin cannot patch /auth/branding/
                school_user = User.objects.create_user(username='sch_u', password='password123', role='school')
                sch_client = APIClient()
                sch_client.force_authenticate(user=school_user)
                denied = sch_client.patch('/api/v1/auth/branding/', {'clear_logo': 'true'}, format='multipart')
                self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

                # Clear avatar and site logo
                self.client.patch('/api/v1/auth/me/', {'clear_avatar': 'true'}, format='multipart')
                self.client.patch('/api/v1/auth/branding/', {'clear_logo': 'true'}, format='multipart')
