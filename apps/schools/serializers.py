from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import serializers
from core.utils import USERNAME_PATTERN, MAX_UPLOAD_IMAGE_BYTES, validate_uploaded_raster_image
from .models import School
from .password_vault import encrypt_school_password, decrypt_school_password

User = get_user_model()


class SchoolAdminUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'phone', 'is_active']


class SchoolSerializer(serializers.ModelSerializer):
    code = serializers.CharField(required=False, allow_blank=True)
    affiliation_number = serializers.CharField(required=False, allow_blank=True, allow_null=True, default='')
    total_students = serializers.SerializerMethodField()
    total_teachers = serializers.SerializerMethodField()
    approved_students_count = serializers.SerializerMethodField()
    pending_students_count = serializers.SerializerMethodField()
    approved_teachers_count = serializers.SerializerMethodField()
    pending_teachers_count = serializers.SerializerMethodField()
    all_students_approved = serializers.SerializerMethodField()
    student_card_total = serializers.SerializerMethodField()
    teacher_card_total = serializers.SerializerMethodField()
    total_card_amount = serializers.SerializerMethodField()
    total_paid = serializers.SerializerMethodField()
    advance_paid = serializers.SerializerMethodField()
    regular_paid = serializers.SerializerMethodField()
    balance_due = serializers.SerializerMethodField()
    advance_credit = serializers.SerializerMethodField()
    admin_user = serializers.SerializerMethodField()
    current_admin_password = serializers.SerializerMethodField()
    admin_username = serializers.CharField(write_only=True, required=False, allow_blank=True)
    admin_password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    admin_email = serializers.EmailField(write_only=True, required=False, allow_blank=True, allow_null=True)
    admin_is_active = serializers.BooleanField(write_only=True, required=False)
    clear_logo = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = School
        fields = [
            'id', 'name', 'code', 'affiliation_number', 'address',
            'city', 'state', 'postal_code', 'phone', 'email', 'website',
            'principal_name', 'logo', 'clear_logo', 'status', 'subscription_plan',
            'card_price', 'teacher_card_price',
            'total_students', 'total_teachers',
            'approved_students_count', 'pending_students_count',
            'approved_teachers_count', 'pending_teachers_count',
            'all_students_approved',
            'student_card_total', 'teacher_card_total', 'total_card_amount',
            'total_paid', 'advance_paid', 'regular_paid', 'balance_due', 'advance_credit',
            'admin_user', 'current_admin_password',
            'admin_username', 'admin_password', 'admin_email', 'admin_is_active',
            'created_at', 'updated_at'
        ]

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable = data.copy()
        elif isinstance(data, dict):
            mutable = dict(data)
        else:
            mutable = data

        if isinstance(mutable, dict):
            website = str(mutable.get('website') or '').strip()
            if website and not website.startswith(('http://', 'https://')):
                mutable['website'] = f"https://{website}"
            if mutable.get('website') == '':
                mutable['website'] = None
            if mutable.get('email') == '':
                mutable['email'] = None
        return super().to_internal_value(mutable)

    def validate_logo(self, value):
        if value:
            validate_uploaded_raster_image(value, max_bytes=MAX_UPLOAD_IMAGE_BYTES)
        return value

    def validate(self, attrs):
        admin_username = attrs.get('admin_username')
        admin_password = attrs.get('admin_password')

        if admin_username is not None:
            cleaned_uname = admin_username.strip()
            attrs['admin_username'] = cleaned_uname
            if cleaned_uname and not USERNAME_PATTERN.match(cleaned_uname):
                raise serializers.ValidationError({
                    "admin_username": ["Username may only contain letters, numbers, and @/./+/-/_ characters."]
                })

        if admin_password is not None:
            cleaned_pwd = admin_password.strip()
            attrs['admin_password'] = cleaned_pwd
            if cleaned_pwd and len(cleaned_pwd) < 6:
                raise serializers.ValidationError({
                    "admin_password": ["Password must be at least 6 characters long."]
                })

        if not self.instance:
            uname = (attrs.get('admin_username') or '').strip()
            pwd = (attrs.get('admin_password') or '').strip()
            if uname and not pwd:
                raise serializers.ValidationError({
                    "admin_password": ["Password is required when creating a school admin account."]
                })
            if pwd and not uname:
                raise serializers.ValidationError({
                    "admin_username": ["Username is required when providing an admin password."]
                })
            if uname and User.objects.filter(username__iexact=uname).exists():
                raise serializers.ValidationError({
                    "admin_username": ["This username is already taken. Please choose another."]
                })
        if attrs.get('card_price') is not None and attrs['card_price'] < 0:
            raise serializers.ValidationError({"card_price": ["Student card price cannot be negative."]})
        if attrs.get('teacher_card_price') is not None and attrs['teacher_card_price'] < 0:
            raise serializers.ValidationError({"teacher_card_price": ["Teacher card price cannot be negative."]})

        return attrs

    def _get_billing_summary(self, obj):
        cached = getattr(obj, '_billing_summary_cache', None)
        if cached is not None:
            return cached

        students_qs = list(obj.students.all()) if hasattr(obj, 'students') else []
        student_count = len(students_qs)
        approved_students_count = sum(
            1
            for s in students_qs
            if (getattr(s, 'id_card_status', '') or '').lower() in ('approved', 'printed', 'delivered', 'completed')
        )
        pending_students_count = max(0, student_count - approved_students_count)
        all_students_approved = student_count > 0 and pending_students_count == 0
        teachers_qs = list(obj.teachers.all()) if hasattr(obj, 'teachers') else []
        teacher_count = len(teachers_qs)
        approved_teachers_count = sum(
            1
            for t in teachers_qs
            if (getattr(t, 'id_card_status', '') or '').lower() in ('approved', 'printed', 'delivered', 'completed')
        )
        pending_teachers_count = max(0, teacher_count - approved_teachers_count)
        stu_price = Decimal(obj.card_price or 0)
        tch_price = Decimal(obj.teacher_card_price or 0)

        student_total = stu_price * student_count
        teacher_total = tch_price * teacher_count
        gross_total = student_total + teacher_total

        advance_paid = Decimal('0.00')
        regular_paid = Decimal('0.00')
        if hasattr(obj, 'payments'):
            for p in obj.payments.all():
                if p.status != 'completed':
                    continue
                amt = Decimal(p.amount or 0)
                if getattr(p, 'payment_type', 'regular') == 'advance':
                    advance_paid += amt
                else:
                    regular_paid += amt

        total_paid = advance_paid + regular_paid
        balance_due = max(Decimal('0.00'), gross_total - total_paid)
        advance_credit = max(Decimal('0.00'), total_paid - gross_total)

        summary = {
            'total_students': student_count,
            'total_teachers': teacher_count,
            'approved_students_count': approved_students_count,
            'pending_students_count': pending_students_count,
            'approved_teachers_count': approved_teachers_count,
            'pending_teachers_count': pending_teachers_count,
            'all_students_approved': all_students_approved,
            'student_card_total': float(student_total),
            'teacher_card_total': float(teacher_total),
            'total_card_amount': float(gross_total),
            'total_paid': float(total_paid),
            'advance_paid': float(advance_paid),
            'regular_paid': float(regular_paid),
            'balance_due': float(balance_due),
            'advance_credit': float(advance_credit),
        }
        obj._billing_summary_cache = summary
        return summary

    def get_total_students(self, obj):
        return self._get_billing_summary(obj)['total_students']

    def get_total_teachers(self, obj):
        return self._get_billing_summary(obj)['total_teachers']

    def get_approved_students_count(self, obj):
        return self._get_billing_summary(obj)['approved_students_count']

    def get_pending_students_count(self, obj):
        return self._get_billing_summary(obj)['pending_students_count']

    def get_approved_teachers_count(self, obj):
        return self._get_billing_summary(obj)['approved_teachers_count']

    def get_pending_teachers_count(self, obj):
        return self._get_billing_summary(obj)['pending_teachers_count']

    def get_all_students_approved(self, obj):
        return self._get_billing_summary(obj)['all_students_approved']

    def get_student_card_total(self, obj):
        return self._get_billing_summary(obj)['student_card_total']

    def get_teacher_card_total(self, obj):
        return self._get_billing_summary(obj)['teacher_card_total']

    def get_total_card_amount(self, obj):
        return self._get_billing_summary(obj)['total_card_amount']

    def get_total_paid(self, obj):
        return self._get_billing_summary(obj)['total_paid']

    def get_advance_paid(self, obj):
        return self._get_billing_summary(obj)['advance_paid']

    def get_regular_paid(self, obj):
        return self._get_billing_summary(obj)['regular_paid']

    def get_balance_due(self, obj):
        return self._get_billing_summary(obj)['balance_due']

    def get_advance_credit(self, obj):
        return self._get_billing_summary(obj)['advance_credit']

    def get_admin_user(self, obj):
        for u in obj.users.all():
            if u.role == 'school':
                return SchoolAdminUserSerializer(u).data
        return None

    def get_current_admin_password(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return ''
        if not (user.is_superuser or getattr(user, 'role', '') == 'admin'):
            return ''
        return decrypt_school_password(getattr(obj, 'admin_password_encrypted', ''))

    @transaction.atomic
    def create(self, validated_data):
        validated_data.pop('clear_logo', None)
        admin_username = (validated_data.pop('admin_username', None) or '').strip()
        admin_password = (validated_data.pop('admin_password', None) or '').strip()
        admin_email = (validated_data.pop('admin_email', None) or '').strip()
        admin_is_active = validated_data.pop('admin_is_active', None)

        if admin_username and admin_password:
            validated_data['admin_password_encrypted'] = encrypt_school_password(admin_password)

        school = School.objects.create(**validated_data)

        if admin_username and admin_password:
            User.objects.create_user(
                username=admin_username,
                email=admin_email,
                password=admin_password,
                role='school',
                school=school,
                first_name=validated_data.get('principal_name') or school.name,
                is_active=admin_is_active if admin_is_active is not None else True,
            )
        return school

    @transaction.atomic
    def update(self, instance, validated_data):
        admin_username = validated_data.pop('admin_username', None)
        admin_password = validated_data.pop('admin_password', None)
        admin_email = validated_data.pop('admin_email', None)
        admin_is_active = validated_data.pop('admin_is_active', None)
        clear_logo = validated_data.pop('clear_logo', False)

        old_logo_name = instance.logo.name if instance.logo else None
        old_logo_storage = instance.logo.storage if instance.logo else None

        if clear_logo and 'logo' not in validated_data:
            validated_data['logo'] = None

        school = super().update(instance, validated_data)

        if old_logo_name and ('logo' in validated_data or clear_logo):
            new_logo_name = school.logo.name if school.logo else None
            if new_logo_name != old_logo_name and old_logo_storage:
                def _remove_old_logo(storage=old_logo_storage, name=old_logo_name):
                    try:
                        if storage.exists(name):
                            storage.delete(name)
                    except Exception:
                        pass
                transaction.on_commit(_remove_old_logo)

        admin_user = school.users.filter(role='school').first()
        if admin_user:
            if admin_username and admin_username != admin_user.username:
                if User.objects.filter(username__iexact=admin_username).exclude(id=admin_user.id).exists():
                    raise serializers.ValidationError({"admin_username": ["Username already exists."]})
                admin_user.username = admin_username
            if admin_email is not None:
                admin_user.email = (admin_email or '').strip()
            if admin_password:
                admin_user.set_password(admin_password)
                school.admin_password_encrypted = encrypt_school_password(admin_password)
                school.save(update_fields=['admin_password_encrypted'])
            if admin_is_active is not None:
                admin_user.is_active = admin_is_active
            admin_user.save()
        elif admin_username and admin_password:
            if User.objects.filter(username__iexact=admin_username).exists():
                raise serializers.ValidationError({"admin_username": ["Username already exists."]})
            User.objects.create_user(
                username=admin_username,
                email=(admin_email or '').strip(),
                password=admin_password,
                role='school',
                school=school,
                first_name=school.principal_name or school.name,
                is_active=admin_is_active if admin_is_active is not None else True,
            )
            school.admin_password_encrypted = encrypt_school_password(admin_password)
            school.save(update_fields=['admin_password_encrypted'])

        return school
