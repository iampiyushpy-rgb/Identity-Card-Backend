# Generated manually to restore consistent School ordering

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('schools', '0002_alter_school_options_alter_school_subscription_plan'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='school',
            options={'ordering': ['-created_at']},
        ),
    ]

