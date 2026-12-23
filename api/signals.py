"""Signal handlers for notification-triggering domain events."""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import MatchAlertPreference, Notification, RequestMatch
from .services.notifications import notify


@receiver(post_save, sender=RequestMatch)
def notify_request_match_created(sender, instance, created, **kwargs):
    if not created:
        return

    preference = MatchAlertPreference.objects.filter(
        provider_id=instance.provider_id
    ).first()
    frequency = (
        preference.frequency
        if preference
        else MatchAlertPreference.Frequency.INSTANT
    )
    if frequency != MatchAlertPreference.Frequency.INSTANT:
        return

    service_request = instance.service_request
    provider = instance.provider
    User = get_user_model()
    admin_user_ids = list(
        provider.admins.values_list("user_id", flat=True).distinct()
    )
    users = User.objects.filter(pk__in=admin_user_ids)
    push_allowed = preference.is_active if preference else True
    data = {
        "service_request_id": service_request.id,
        "match_id": instance.id,
        "provider_id": provider.id,
    }
    for user in users:
        notify(
            user,
            Notification.Type.REQUEST_MATCHED,
            data=data,
            dedup_key=f"request_matched:{service_request.id}:{provider.id}",
            title="New matching service request",
            body=f"{service_request.title} matches {provider.name}.",
            push_allowed=push_allowed,
        )
    RequestMatch.objects.filter(
        pk=instance.pk, notified_at__isnull=True
    ).update(notified_at=timezone.now())
