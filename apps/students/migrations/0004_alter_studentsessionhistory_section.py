# Generated manually to allow optional section in StudentSessionHistory

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0002_initial'),
        ('students', '0003_student_photo_number'),
    ]

    operations = [
        migrations.AlterField(
            model_name='studentsessionhistory',
            name='section',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, to='academics.section'),
        ),
    ]

