# Generated migration for warranty periods and booking warranty expiry.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0003_review_editing_and_history'),
    ]

    operations = [
        migrations.AddField(
            model_name='bid',
            name='warranty_days',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='quote',
            name='warranty_days',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='booking',
            name='warranty_days',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='booking',
            name='warranty_expires_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
