"""Notification creation, delivery queue processing and match summaries."""

from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core import mail as django_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from ..models import (
    Device,
    MatchAlertPreference,
    Notification,
    NotificationDelivery,
    NotificationPreference,
    ProviderAdmin,
    RequestMatch,
)
from . import fcm

MAX_DELIVERY_ATTEMPTS = 5
RETRY_BACKOFF_SECONDS = 60

# Transactional email is sent only for events involving money or commitments.
# VISIT_ACCEPTED is intentionally excluded: accepting a Visit also creates a
# BID_ACCEPTED notification, and each party must receive exactly one email.
CRITICAL_EMAIL_TYPES = frozenset(
    {
        Notification.Type.BID_ACCEPTED,
        Notification.Type.BOOKING_PAID,
        Notification.Type.SCHEDULE_ACCEPTED,
        Notification.Type.BOOKING_AWAITING_CONFIRMATION,
        Notification.Type.BOOKING_COMPLETION_CONFIRMED,
        Notification.Type.BOOKING_CANCELLED,
        Notification.Type.BOOKING_REFUNDED,
        Notification.Type.WARRANTY_CLAIM_OPENED,
        Notification.Type.WARRANTY_CLAIM_RESOLVED,
        Notification.Type.WARRANTY_CLAIM_REJECTED,
    }
)

_EMAIL_EVENT_MESSAGES = {
    Notification.Type.BID_ACCEPTED: (
        "A bid for your service request has been accepted."
    ),
    Notification.Type.BOOKING_PAID: (
        "The booking payment has been received and is held by ZigZig."
    ),
    Notification.Type.SCHEDULE_ACCEPTED: (
        "A schedule proposal for your booking has been accepted."
    ),
    Notification.Type.BOOKING_AWAITING_CONFIRMATION: (
        "The confirmation window for your booking is now open."
    ),
    Notification.Type.BOOKING_COMPLETION_CONFIRMED: (
        "Booking completion has been confirmed and the payout has been released."
    ),
    Notification.Type.BOOKING_CANCELLED: (
        "Your booking has been cancelled. Any applicable refund is handled "
        "through ZigZig's payment flow."
    ),
    Notification.Type.BOOKING_REFUNDED: (
        "Your booking has been refunded through ZigZig's payment flow."
    ),
    Notification.Type.WARRANTY_CLAIM_OPENED: (
        "A warranty claim has been opened for a booking."
    ),
    Notification.Type.WARRANTY_CLAIM_RESOLVED: (
        "A warranty claim for a booking has been resolved."
    ),
    Notification.Type.WARRANTY_CLAIM_REJECTED: (
        "A warranty claim for a booking has been rejected."
    ),
}

_DEFAULT_TITLES = {
    Notification.Type.REQUEST_MATCHED: "New matching service request",
    Notification.Type.BID_RECEIVED: "New bid received",
    Notification.Type.BID_ACCEPTED: "Bid accepted",
    Notification.Type.BID_REJECTED: "Bid rejected",
    Notification.Type.BID_NEEDS_REVIEW: "Bid needs review",
    Notification.Type.BOOKING_MARKED_COMPLETE: "Booking marked complete",
    Notification.Type.BOOKING_COMPLETION_CONFIRMED: "Booking completion confirmed",
    Notification.Type.WARRANTY_CLAIM_OPENED: "New warranty claim",
    Notification.Type.WARRANTY_CLAIM_RESPONDED: "Warranty claim updated",
    Notification.Type.WARRANTY_CLAIM_RESOLVED: "Warranty claim resolved",
    Notification.Type.WARRANTY_CLAIM_REJECTED: "Warranty claim rejected",
    Notification.Type.VISIT_PROPOSED: "Visit proposed",
    Notification.Type.VISIT_ACCEPTED: "Visit accepted",
    Notification.Type.BID_COUNTERED: "Bid countered",
    Notification.Type.BOOKING_PAID: "Booking paid",
    Notification.Type.BOOKING_CANCELLED: "Booking cancelled",
    Notification.Type.BOOKING_REFUNDED: "Booking refunded",
    Notification.Type.BOOKING_AWAITING_CONFIRMATION: "Booking awaiting confirmation",
    Notification.Type.SCHEDULE_PROPOSED: "Schedule proposed",
    Notification.Type.SCHEDULE_ACCEPTED: "Schedule accepted",
    Notification.Type.SCHEDULE_REJECTED: "Schedule rejected",
    Notification.Type.SYSTEM: "Notification",
}


def _push_enabled_for_user(user):
    preference = (
        NotificationPreference.objects.filter(user=user)
        .only("push_enabled")
        .first()
    )
    return True if preference is None else preference.push_enabled


def send_push(device, notification):
    """Indirection kept patchable in tests."""

    return fcm.send_push(device, notification)


def _create_delivery(notification, *, push_allowed=True):
    is_enabled = push_allowed and _push_enabled_for_user(notification.recipient)
    status = (
        NotificationDelivery.Status.PENDING
        if is_enabled
        else NotificationDelivery.Status.IGNORED
    )
    return NotificationDelivery.objects.create(
        notification=notification,
        channel=NotificationDelivery.Channel.PUSH,
        status=status,
        scheduled_for=timezone.now(),
        last_error="" if is_enabled else "push notifications disabled.",
    )


def _create_email_delivery(notification):
    """Queue a transactional email; email ignores push preferences/opt-outs."""

    return NotificationDelivery.objects.create(
        notification=notification,
        channel=NotificationDelivery.Channel.EMAIL,
        status=NotificationDelivery.Status.PENDING,
        scheduled_for=timezone.now(),
        last_error="",
    )


def notify(
    recipient,
    type,
    data=None,
    dedup_key=None,
    *,
    title=None,
    body=None,
    push_allowed=True,
    email_allowed=True,
):
    """Create an idempotent in-app notification and its queued deliveries.

    This function only writes to the database. Callers should invoke it inside
    the same transaction as the domain change; no external service is called
    during the HTTP request. Critical events also queue a transactional email
    delivery when ``email_allowed`` is true; email ignores push preferences.
    """

    if recipient is None:
        return None
    if isinstance(recipient, int):
        recipient = get_user_model().objects.filter(pk=recipient).first()
        if recipient is None:
            return None

    data = data or {}
    dedup_key = dedup_key or f"{type}:{uuid4().hex}"
    title = title or _DEFAULT_TITLES.get(type, "Notification")
    body = body or title

    with transaction.atomic():
        notification, created = Notification.objects.get_or_create(
            recipient=recipient,
            dedup_key=dedup_key,
            defaults={
                "type": type,
                "title": title,
                "body": body,
                "data": data,
            },
        )
        if created:
            _create_delivery(notification, push_allowed=push_allowed)
            if email_allowed and notification.type in CRITICAL_EMAIL_TYPES:
                _create_email_delivery(notification)
    return notification


def notify_provider_admins(
    provider,
    type,
    data=None,
    dedup_key=None,
    *,
    title=None,
    body=None,
    push_allowed=True,
    email_allowed=True,
):
    """Notify every distinct administrator of a provider."""

    provider_id = provider if isinstance(provider, int) else provider.pk
    admin_user_ids = list(
        ProviderAdmin.objects.filter(provider_id=provider_id)
        .values_list("user_id", flat=True)
        .distinct()
    )
    if not admin_user_ids:
        return []
    users = get_user_model().objects.filter(pk__in=admin_user_ids)
    return [
        notify(
            user,
            type,
            data=data,
            dedup_key=dedup_key,
            title=title,
            body=body,
            push_allowed=push_allowed,
            email_allowed=email_allowed,
        )
        for user in users
    ]


def _claim_batch(batch_size):
    now = timezone.now()
    with transaction.atomic():
        deliveries = list(
            NotificationDelivery.objects.select_for_update(
                skip_locked=True, of=("self",)
            )
            .filter(
                status__in=[
                    NotificationDelivery.Status.PENDING,
                    NotificationDelivery.Status.FAILED,
                ],
                attempts__lt=MAX_DELIVERY_ATTEMPTS,
                scheduled_for__lte=now,
            )
            .order_by("scheduled_for", "id")[:batch_size]
        )
        for delivery in deliveries:
            delivery.status = NotificationDelivery.Status.CLAIMED
            delivery.attempts += 1
            delivery.save(update_fields=["status", "attempts"])
        return [delivery.pk for delivery in deliveries]


def _mark_ignored(delivery, reason):
    delivery.status = NotificationDelivery.Status.IGNORED
    delivery.last_error = reason
    delivery.save(update_fields=["status", "last_error"])
    return delivery.status


def _mark_sent(delivery):
    delivery.status = NotificationDelivery.Status.SENT
    delivery.sent_at = timezone.now()
    delivery.last_error = ""
    delivery.save(update_fields=["status", "sent_at", "last_error"])
    return delivery.status


def _mark_failed(delivery, error):
    delivery.status = NotificationDelivery.Status.FAILED
    delivery.last_error = str(error)[:2000]
    if delivery.attempts < MAX_DELIVERY_ATTEMPTS:
        backoff = RETRY_BACKOFF_SECONDS * (2 ** (delivery.attempts - 1))
        delivery.scheduled_for = timezone.now() + timedelta(seconds=backoff)
    delivery.save(update_fields=["status", "last_error", "scheduled_for"])
    return delivery.status


def _process_email_delivery(delivery, notification):
    recipient = notification.recipient
    if not recipient.email:
        return _mark_ignored(delivery, "recipient has no email address.")
    try:
        send_email(notification)
    except Exception as exc:
        return _mark_failed(delivery, str(exc) or "Email delivery failed.")
    return _mark_sent(delivery)


def _process_delivery(delivery_id):
    delivery = (
        NotificationDelivery.objects.select_related("notification__recipient")
        .filter(pk=delivery_id)
        .first()
    )
    if delivery is None or delivery.status != NotificationDelivery.Status.CLAIMED:
        return None

    notification = delivery.notification
    if delivery.channel == NotificationDelivery.Channel.EMAIL:
        return _process_email_delivery(delivery, notification)

    recipient = notification.recipient
    if not _push_enabled_for_user(recipient):
        return _mark_ignored(delivery, "push notifications disabled.")

    devices = list(Device.objects.filter(user=recipient))
    if not devices:
        return _mark_ignored(delivery, "no registered devices.")

    sent = False
    unregistered_errors = []
    transient_errors = []
    for device in devices:
        try:
            send_push(device, notification)
            sent = True
        except fcm.UnregisteredError as exc:
            unregistered_errors.append(str(exc) or "unregistered device.")
            device.delete()
        except Exception as exc:
            transient_errors.append(str(exc) or "FCM delivery failed.")

    if sent:
        return _mark_sent(delivery)

    if unregistered_errors and not transient_errors:
        return _mark_ignored(
            delivery,
            "; ".join(unregistered_errors),
        )

    return _mark_failed(
        delivery,
        "; ".join(transient_errors + unregistered_errors) or "FCM delivery failed.",
    )


def _email_reference(notification):
    data = notification.data or {}
    parts = []
    if data.get("booking_id"):
        parts.append(f"Booking #{data['booking_id']}")
    if data.get("warranty_claim_id"):
        parts.append(f"Warranty claim #{data['warranty_claim_id']}")
    elif data.get("bid_id"):
        parts.append(f"Bid #{data['bid_id']}")
    return " · ".join(parts)


def send_email(notification):
    """Render and send one transactional critical-event email."""

    recipient = notification.recipient
    event_message = _EMAIL_EVENT_MESSAGES.get(
        notification.type,
        "There is an update to your ZigZig booking or request.",
    )
    context = {
        "recipient_name": recipient.username or "there",
        "event_title": notification.title,
        "event_message": event_message,
        "reference": _email_reference(notification),
    }
    subject = f"ZigZig: {notification.title}"
    text_body = render_to_string("emails/critical_event.txt", context)
    html_body = render_to_string("emails/critical_event.html", context)
    return django_mail.send_mail(
        subject,
        text_body,
        None,
        [recipient.email],
        html_message=html_body,
        using="default",
    )


def process_notifications(batch_size=100):
    """Claim and process due push/email deliveries with retry/backoff."""

    counts = {
        NotificationDelivery.Status.SENT: 0,
        NotificationDelivery.Status.FAILED: 0,
        NotificationDelivery.Status.IGNORED: 0,
    }
    while True:
        batch_ids = _claim_batch(batch_size)
        if not batch_ids:
            break
        for delivery_id in batch_ids:
            status = _process_delivery(delivery_id)
            if status in counts:
                counts[status] += 1
    return counts


def _period_key(now, frequency, timezone_name=None):
    try:
        local_now = now.astimezone(ZoneInfo(timezone_name or "UTC"))
    except Exception:
        local_now = now
    if frequency == MatchAlertPreference.Frequency.DAILY:
        return local_now.date().isoformat()
    iso = local_now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def send_match_summaries(now=None):
    """Send daily/weekly match digests and mark included matches as notified."""

    now = now or timezone.now()
    User = get_user_model()
    summaries = 0

    preferences = MatchAlertPreference.objects.select_related("provider").filter(
        frequency__in=[
            MatchAlertPreference.Frequency.DAILY,
            MatchAlertPreference.Frequency.WEEKLY,
        ]
    )
    for preference in preferences:
        period_days = (
            1
            if preference.frequency == MatchAlertPreference.Frequency.DAILY
            else 7
        )
        since = now - timedelta(days=period_days)
        matches = list(
            RequestMatch.objects.filter(
                provider_id=preference.provider_id,
                dismissed_at__isnull=True,
                notified_at__isnull=True,
                matched_at__gte=since,
                matched_at__lte=now,
            )
            .select_related("service_request")
            .order_by("matched_at")
        )
        if not matches:
            continue

        admin_user_ids = list(
            ProviderAdmin.objects.filter(provider_id=preference.provider_id)
            .values_list("user_id", flat=True)
            .distinct()
        )
        if not admin_user_ids:
            continue

        users = User.objects.filter(pk__in=admin_user_ids)
        match_ids = [match.pk for match in matches]
        service_request_ids = [match.service_request_id for match in matches]
        label = "Daily" if period_days == 1 else "Weekly"
        title = f"{label} match summary"
        body = (
            f"You have {len(matches)} new matching service request(s) "
            f"for {preference.provider.name}."
        )
        data = {
            "provider_id": preference.provider_id,
            "match_ids": match_ids,
            "service_request_ids": service_request_ids,
        }

        for user in users:
            user_preference = (
                NotificationPreference.objects.filter(user=user)
                .only("timezone")
                .first()
            )
            period_key = _period_key(
                now,
                preference.frequency,
                user_preference.timezone if user_preference else "UTC",
            )
            notify(
                user,
                Notification.Type.REQUEST_MATCHED,
                data=data,
                dedup_key=(
                    f"match_summary:{preference.provider_id}:"
                    f"{preference.frequency}:{period_key}"
                ),
                title=title,
                body=body,
                push_allowed=preference.is_active,
            )
            summaries += 1

        RequestMatch.objects.filter(
            pk__in=match_ids, notified_at__isnull=True
        ).update(notified_at=now)

    return summaries
