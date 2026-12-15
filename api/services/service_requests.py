"""Service-layer operations for service requests."""

from django.db import transaction
from django.utils import timezone

from api.models import RequestStatusHistory, ServiceRequest


def close_if_expired(service_request, changed_by=None):
    """Move a single open request to `expired` when its deadline has passed."""
    if service_request.status != ServiceRequest.Status.OPEN:
        return False
    if service_request.expires_at > timezone.now():
        return False

    service_request.status = ServiceRequest.Status.EXPIRED
    service_request.save(update_fields=["status"])
    RequestStatusHistory.objects.create(
        service_request=service_request,
        previous_status=ServiceRequest.Status.OPEN,
        new_status=ServiceRequest.Status.EXPIRED,
        changed_by=changed_by,
    )
    return True


def expire_overdue_requests():
    """Lazily close every open request whose expiration date has passed."""
    now = timezone.now()
    ids = list(
        ServiceRequest.objects.filter(
            status=ServiceRequest.Status.OPEN,
            expires_at__lte=now,
        ).values_list("id", flat=True)
    )

    for request_id in ids:
        with transaction.atomic():
            service_request = (
                ServiceRequest.objects.select_for_update().filter(pk=request_id).first()
            )
            if service_request is not None:
                close_if_expired(service_request)
