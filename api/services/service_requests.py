"""Service-layer operations for service requests."""

from django.db import transaction
from django.utils import timezone

from api.models import Bid, RequestStatusHistory, ServiceRequest


def close_if_expired(service_request, changed_by=None):
    """Move a single open request to `expired` when its deadline has passed.

    Expiring a PublicService also cancels open/awarded Visits originated from it
    and closes pending negotiation bids. A Visit expires/cancels its own bids.
    """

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
    service_request.bids.filter(
        status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
    ).update(status=Bid.Status.EXPIRED)
    if service_request.kind == ServiceRequest.Kind.PUBLIC_SERVICE:
        from .bookings import cancel_unfinished_visits

        cancel_unfinished_visits(service_request, changed_by)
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
