from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.payments.models import Payment
from apps.schools.models import School
from apps.teachers.models import Teacher

User = get_user_model()


class PaymentsPermissionsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.super_admin = User.objects.create_user(
            username='pay_super',
            password='password123',
            role='admin',
        )
        self.school_a = School.objects.create(name='Pay School A', code='PAY01', status='active')
        self.school_b = School.objects.create(name='Pay School B', code='PAY02', status='active')
        self.school_a_admin = User.objects.create_user(
            username='pay_admin_a',
            password='password123',
            role='school',
            school=self.school_a,
        )
        self.teacher_a_user = User.objects.create_user(
            username='pay_teacher_a',
            first_name='Pay',
            last_name='Teacher',
            password='password123',
            role='teacher',
            school=self.school_a,
        )
        Teacher.objects.create(
            user=self.teacher_a_user,
            school=self.school_a,
            employee_id='EMP-PAY-A1',
        )

        self.pay_a = Payment.objects.create(
            school=self.school_a,
            amount=Decimal('2500.00'),
            payment_date=date(2026, 1, 15),
            transaction_id='TXN-A-1',
            receipt_number='RCPT-A-1',
            payment_mode='UPI',
            status='completed',
        )
        self.pay_b = Payment.objects.create(
            school=self.school_b,
            amount=Decimal('9000.00'),
            payment_date=date(2026, 1, 16),
            transaction_id='TXN-B-1',
            receipt_number='RCPT-B-1',
            payment_mode='Cash',
            status='completed',
        )

    def test_teacher_forbidden_from_payments_and_summary(self):
        self.client.force_authenticate(user=self.teacher_a_user)
        list_res = self.client.get('/api/v1/payments/')
        summary_res = self.client.get('/api/v1/payments/summary/')
        self.assertEqual(list_res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(summary_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_school_admin_sees_only_own_school_payments_and_super_admin_creates(self):
        self.client.force_authenticate(user=self.school_a_admin)
        list_res = self.client.get('/api/v1/payments/')
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        rows = list_res.data.get('results', list_res.data)
        self.assertEqual([r['id'] for r in rows], [self.pay_a.id])

        summary_res = self.client.get('/api/v1/payments/summary/')
        self.assertEqual(summary_res.status_code, status.HTTP_200_OK)
        self.assertEqual(summary_res.data['total_completed'], 2500.0)
        self.assertEqual(summary_res.data['total_transactions'], 1)

        # School admin cannot create payment
        deny_create = self.client.post(
            '/api/v1/payments/',
            {
                'school': self.school_a.id,
                'amount': '1000.00',
                'payment_date': '2026-02-01',
                'payment_mode': 'UPI',
                'status': 'completed',
            },
            format='json',
        )
        self.assertEqual(deny_create.status_code, status.HTTP_403_FORBIDDEN)

        # Super admin can record payment cleanly
        self.client.force_authenticate(user=self.super_admin)
        ok_create = self.client.post(
            '/api/v1/payments/',
            {
                'school': self.school_a.id,
                'amount': '1500.00',
                'payment_date': '2026-02-01',
                'payment_mode': 'Bank Transfer',
                'status': 'completed',
            },
            format='json',
        )
        self.assertEqual(ok_create.status_code, status.HTTP_201_CREATED)

        # Super admin records advance QR payment and both admin & school see payment_type & QR mode
        adv_create = self.client.post(
            '/api/v1/payments/',
            {
                'school': self.school_a.id,
                'amount': '1000.00',
                'payment_date': '2026-02-05',
                'payment_mode': 'QR',
                'payment_type': 'advance',
                'status': 'completed',
                'description': 'Advance payment via QR',
            },
            format='json',
        )
        self.assertEqual(adv_create.status_code, status.HTTP_201_CREATED)
        self.assertEqual(adv_create.data['payment_type'], 'advance')
        self.assertEqual(adv_create.data['payment_mode'], 'QR')

        self.client.force_authenticate(user=self.school_a_admin)
        school_list = self.client.get('/api/v1/payments/')
        self.assertEqual(school_list.status_code, status.HTTP_200_OK)
        school_rows = school_list.data.get('results', school_list.data)
        self.assertEqual(len(school_rows), 3)
        self.assertIn('advance', [r['payment_type'] for r in school_rows])

        school_summary = self.client.get('/api/v1/payments/summary/')
        self.assertEqual(school_summary.status_code, status.HTTP_200_OK)
        self.assertEqual(school_summary.data['total_completed'], 5000.0)
        self.assertEqual(school_summary.data['total_advance'], 1000.0)
        self.assertEqual(school_summary.data['total_regular'], 4000.0)
