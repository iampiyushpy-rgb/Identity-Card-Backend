from django.db import models
from django.conf import settings
from core.utils import teacher_photo_upload_path


class Teacher(models.Model):
    CARD_STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('printed', 'Printed'),
        ('delivered', 'Delivered'),
    )

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teacher_profile')
    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='teachers')
    employee_id = models.CharField(max_length=50)
    designation = models.CharField(max_length=100, default='Teacher')
    qualification = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=20, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    dob = models.DateField(blank=True, null=True)
    blood_group = models.CharField(max_length=10, blank=True, null=True)
    father_name = models.CharField(max_length=150, blank=True, null=True)
    photo = models.ImageField(upload_to=teacher_photo_upload_path, blank=True, null=True)
    joining_date = models.DateField(blank=True, null=True)
    id_card_status = models.CharField(max_length=20, choices=CARD_STATUS_CHOICES, default='pending')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['user__first_name', 'employee_id']
        unique_together = ('school', 'employee_id')

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.employee_id})"

    @property
    def full_name(self):
        return f"{self.user.first_name} {self.user.last_name or ''}".strip() or self.user.username
