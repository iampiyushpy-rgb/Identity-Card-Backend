from django.db import models
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    ROLE_CHOICES = (
        ('admin', 'Super Admin'),
        ('school', 'School Admin'),
        ('teacher', 'Teacher'),
    )

    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='admin')
    phone = models.CharField(max_length=20, blank=True, null=True)
    school = models.ForeignKey(
        'schools.School',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users'
    )
    avatar = models.ImageField(upload_to='avatars/', null=True, blank=True)
    display_role = models.CharField(max_length=60, blank=True, default='')
    password_encrypted = models.TextField(blank=True, default='')

    def is_super_admin(self):
        return self.role == 'admin' or self.is_superuser

    def is_school_admin(self):
        return self.role == 'school'

    def is_teacher(self):
        return self.role == 'teacher'

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class SiteSettings(models.Model):
    """Singleton platform branding settings (customizable website logo)."""

    site_logo = models.ImageField(upload_to='site_branding/', null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Site Branding Settings"
