"""Migrate notification models and notification preferences data."""

import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def migrate_preferences(apps, schema_editor):
    MatchAlertPreference = apps.get_model("api", "MatchAlertPreference")
    NotificationPreference = apps.get_model("api", "NotificationPreference")
    ProviderAdmin = apps.get_model("api", "ProviderAdmin")

    frequency_map = {
        "daily_digest": "daily",
        "weekly_digest": "weekly",
    }
    for preference in MatchAlertPreference.objects.all().iterator():
        admin_user_ids = list(
            ProviderAdmin.objects.filter(provider_id=preference.provider_id)
            .values_list("user_id", flat=True)
            .distinct()
        )
        for user_id in admin_user_ids:
            NotificationPreference.objects.get_or_create(
                user_id=user_id,
                defaults={"push_enabled": bool(preference.channel_push)},
            )
        mapped_frequency = frequency_map.get(preference.frequency)
        if mapped_frequency:
            preference.frequency = mapped_frequency
            preference.save(update_fields=["frequency"])


def populate_notification_dedup_key(apps, schema_editor):
    Notification = apps.get_model("api", "Notification")
    for notification in Notification.objects.filter(
        models.Q(dedup_key__isnull=True) | models.Q(dedup_key="")
    ).iterator():
        notification.dedup_key = f"legacy-notification:{notification.pk}"
        notification.save(update_fields=["dedup_key"])


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("api", "0004_warranty_periods"),
    ]

    operations = [
        migrations.RenameModel(
            old_name="NotificationPreference",
            new_name="MatchAlertPreference",
        ),
        migrations.CreateModel(
            name="NotificationPreference",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("push_enabled", models.BooleanField(default=True)),
                ("timezone", models.CharField(default="UTC", max_length=64)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="notification_preference",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="NotificationDelivery",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "channel",
                    models.CharField(
                        choices=[("push", "Push"), ("email", "Email")],
                        default="push",
                        max_length=20,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("claimed", "Claimed"),
                            ("sent", "Sent"),
                            ("failed", "Failed"),
                            ("ignored", "Ignored"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=20,
                    ),
                ),
                ("attempts", models.PositiveIntegerField(default=0)),
                (
                    "scheduled_for",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.TextField(blank=True, default="")),
                (
                    "notification",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="deliveries",
                        to="api.notification",
                    ),
                ),
            ],
            options={
                "ordering": ["scheduled_for", "id"],
            },
        ),
        migrations.CreateModel(
            name="Device",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("registration_id", models.CharField(max_length=255, unique=True)),
                (
                    "id_type",
                    models.CharField(
                        choices=[
                            ("fid", "Firebase installation id"),
                            ("token", "Device token"),
                        ],
                        default="fid",
                        max_length=10,
                    ),
                ),
                (
                    "platform",
                    models.CharField(
                        choices=[("android", "Android"), ("ios", "iOS")],
                        max_length=10,
                    ),
                ),
                (
                    "last_seen_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="devices",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.AddField(
            model_name="notification",
            name="data",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="notification",
            name="dedup_key",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.RenameField(
            model_name="notification",
            old_name="message",
            new_name="body",
        ),
        migrations.RenameField(
            model_name="notification",
            old_name="recipient_user",
            new_name="recipient",
        ),
        migrations.RemoveIndex(
            model_name="notification",
            name="idx_notification_unread",
        ),
        migrations.AddIndex(
            model_name="notification",
            index=models.Index(
                fields=["recipient", "read_at"],
                name="idx_notification_unread",
            ),
        ),
        migrations.AlterField(
            model_name="notification",
            name="type",
            field=models.CharField(
                choices=[
                    ("request_matched", "Request matched"),
                    ("bid_received", "Bid received"),
                    ("bid_accepted", "Bid accepted"),
                    ("bid_rejected", "Bid rejected"),
                    ("bid_needs_review", "Bid needs review"),
                    (
                        "booking_marked_complete",
                        "Booking marked complete",
                    ),
                    (
                        "booking_completion_confirmed",
                        "Booking completion confirmed",
                    ),
                    ("warranty_claim_opened", "Warranty claim opened"),
                    ("warranty_claim_responded", "Warranty claim responded"),
                    ("warranty_claim_resolved", "Warranty claim resolved"),
                    ("warranty_claim_rejected", "Warranty claim rejected"),
                    ("system", "System"),
                ],
                max_length=50,
            ),
        ),
        migrations.RunPython(migrate_preferences, migrations.RunPython.noop),
        migrations.RunPython(
            populate_notification_dedup_key, migrations.RunPython.noop
        ),
        migrations.AlterField(
            model_name="notification",
            name="dedup_key",
            field=models.CharField(max_length=255),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.UniqueConstraint(
                fields=("recipient", "dedup_key"),
                name="uniq_notification_recipient_dedup",
            ),
        ),
        migrations.AlterField(
            model_name="matchalertpreference",
            name="provider",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="match_alert_preference",
                to="api.provider",
            ),
        ),
        migrations.AlterField(
            model_name="matchalertpreference",
            name="frequency",
            field=models.CharField(
                choices=[
                    ("instant", "Instant"),
                    ("daily", "Daily digest"),
                    ("weekly", "Weekly digest"),
                ],
                default="instant",
                max_length=20,
            ),
        ),
        migrations.RemoveField(
            model_name="matchalertpreference",
            name="channel_in_app",
        ),
        migrations.RemoveField(
            model_name="matchalertpreference",
            name="channel_email",
        ),
        migrations.RemoveField(
            model_name="matchalertpreference",
            name="channel_push",
        ),
    ]
