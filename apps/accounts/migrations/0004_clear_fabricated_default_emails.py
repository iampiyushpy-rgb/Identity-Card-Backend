from django.db import migrations


def clear_fabricated_default_emails(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    for user in User.objects.exclude(email='').exclude(email__isnull=True).iterator():
        email_lower = (user.email or '').strip().lower()
        uname_lower = (user.username or '').strip().lower()
        if uname_lower and email_lower in {
            f"{uname_lower}@school.com",
            f"{uname_lower}@school.internal",
        }:
            user.email = ''
            user.save(update_fields=['email'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_remove_user_raw_password'),
    ]

    operations = [
        migrations.RunPython(clear_fabricated_default_emails, migrations.RunPython.noop),
    ]

