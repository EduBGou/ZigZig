"""Booking, payment, scheduling, confirmation and cancellation domain services."""

from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import (
    Bid,
    Booking,
    Notification,
    Payment,
    RequestStatusHistory,
    ScheduleProposal,
    ServiceRequest,
    Visit,
)
from .notifications import notify, notify_provider_admins


class BookingTransitionError(Exception):
    """Raised when a booking/payment/schedule transition is not allowed."""


class BookingValidationError(Exception):
    """Raised for invalid user supplied booking/schedule values."""


def payment_timeout():
    return timedelta(hours=getattr(settings, "BOOKING_PAYMENT_TIMEOUT_HOURS", 24))


def late_cancel_window():
    return timedelta(hours=getattr(settings, "LATE_CANCELLATION_WINDOW_HOURS", 24))


def late_cancel_retention_percent():
    return Decimal(str(getattr(settings, "LATE_CANCELLATION_RETENTION_PERCENT", 10)))


def confirmation_window_hours(kind):
    default = getattr(settings, "CONFIRMATION_WINDOW_HOURS", 48)
    if kind == Booking.Kind.VISIT:
        return getattr(settings, "VISIT_CONFIRMATION_WINDOW_HOURS", default)
    return getattr(settings, "SERVICE_CONFIRMATION_WINDOW_HOURS", default)


def _booking_duration(booking):
    duration = booking.bid.estimated_duration
    if duration is not None and duration > timedelta(0):
        return duration
    # Backward-compatible fallback for legacy bids without a duration.
    return timedelta(hours=1)


def confirmation_window(booking):
    """Return ``(opens_at, closes_at)`` for a scheduled booking, else ``None``."""

    if booking.start_datetime is None:
        return None
    if booking.kind == Booking.Kind.VISIT:
        opens_at = booking.start_datetime
    else:
        opens_at = booking.start_datetime + _booking_duration(booking)
    hours = confirmation_window_hours(booking.kind)
    return opens_at, opens_at + timedelta(hours=hours)


def _money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _record_request_status(service_request, new_status, user=None):
    previous = service_request.status
    if previous == new_status:
        return False
    service_request.status = new_status
    service_request.save(update_fields=["status"])
    RequestStatusHistory.objects.create(
        service_request=service_request,
        previous_status=previous,
        new_status=new_status,
        changed_by=user if getattr(user, "pk", None) else None,
    )
    return True


def _notify_booking_both(
    booking,
    notification_type,
    title,
    body,
    *,
    data=None,
    dedup_suffix="",
    client_email=True,
    provider_email=True,
):
    payload = {
        "booking_id": booking.id,
        "service_request_id": booking.service_request_id,
        "provider_id": booking.bid.provider_id,
        **(data or {}),
    }
    key = f"{notification_type}:{booking.id}"
    if dedup_suffix:
        key = f"{key}:{dedup_suffix}"
    notify(
        booking.service_request.client,
        notification_type,
        data=payload,
        dedup_key=f"{key}:client",
        title=title,
        body=body,
        email_allowed=client_email,
    )
    notify_provider_admins(
        booking.bid.provider_id,
        notification_type,
        data=payload,
        dedup_key=f"{key}:provider",
        title=title,
        body=body,
        email_allowed=provider_email,
    )


def create_booking_for_bid(bid, service_request=None):
    """Create the Booking and its pending Payment after a Bid is accepted."""

    service_request = service_request or bid.service_request
    kind = (
        Booking.Kind.VISIT
        if service_request.kind == ServiceRequest.Kind.VISIT
        else Booking.Kind.EXECUTION
    )
    booking, _ = Booking.objects.get_or_create(
        bid=bid,
        kind=kind,
        defaults={
            "service_request": service_request,
            "status": Booking.Status.AWAITING_PAYMENT,
            "warranty_days": bid.warranty_days,
            "warranty_terms": bid.warranty_terms,
        },
    )
    Payment.objects.get_or_create(
        booking=booking,
        defaults={
            "client": service_request.client,
            "provider": bid.provider,
            "amount": bid.price,
            "status": Payment.Status.PENDING,
        },
    )
    return booking


def _latest_payment(booking):
    payment = booking.payments.order_by("-id").first()
    if payment is None:
        payment = Payment.objects.create(
            booking=booking,
            client=booking.service_request.client,
            provider=booking.bid.provider,
            amount=booking.bid.price,
            status=Payment.Status.PENDING,
        )
    return payment


def _reopen_public_service(service_request, actor=None, now=None):
    """Return an awarded PublicService to open after a provider-side refund/cancel."""

    if service_request.kind == ServiceRequest.Kind.VISIT:
        _record_request_status(service_request, ServiceRequest.Status.CANCELLED, actor)
        return
    if service_request.status != ServiceRequest.Status.AWARDED:
        return
    if service_request.expires_at is not None and service_request.expires_at <= (now or timezone.now()):
        _record_request_status(service_request, ServiceRequest.Status.EXPIRED, actor)
    else:
        _record_request_status(service_request, ServiceRequest.Status.OPEN, actor)


def _mark_accepted_bid_cancelled(bid_id):
    Bid.objects.filter(pk=bid_id, status=Bid.Status.ACCEPTED).update(
        status=Bid.Status.CANCELLED
    )


def cancel_booking(
    booking,
    actor,
    actor_side,
    *,
    now=None,
    from_public_service=False,
    apply_late_penalty=None,
    payment_timeout=False,
):
    """Cancel a booking and settle its payment according to the refund rules."""

    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        if booking.status in (
            Booking.Status.COMPLETED,
            Booking.Status.REFUNDED,
            Booking.Status.CANCELLED,
        ):
            raise BookingTransitionError("this booking cannot be cancelled.")
        if booking.status == Booking.Status.AWAITING_CONFIRMATION:
            raise BookingTransitionError(
                "cancellation is not allowed after the confirmation window opens."
            )
        if booking.start_datetime is not None and now >= booking.start_datetime:
            raise BookingTransitionError(
                "cancellation is not allowed after execution starts or the confirmation window opens."
            )
        window = confirmation_window(booking)
        if window is not None and now >= window[0]:
            raise BookingTransitionError(
                "cancellation is not allowed after the confirmation window opens."
            )

        service_request = booking.service_request
        payment = _latest_payment(booking)
        side = actor_side
        if from_public_service and apply_late_penalty is None:
            apply_late_penalty = True
        if apply_late_penalty is None:
            apply_late_penalty = side == Bid.Side.CLIENT

        amount = _money(payment.amount)
        paid = payment.status == Payment.Status.HELD

        if paid and apply_late_penalty:
            late = (
                booking.start_datetime is not None
                and (booking.start_datetime - now) < late_cancel_window()
            )
            if late:
                percent = late_cancel_retention_percent()
                retained = _money(amount * percent / Decimal("100"))
                refunded = _money(amount - retained)
                payment.status = Payment.Status.PARTIALLY_REFUNDED
                payment.refunded_amount = refunded
                payment.provider_payout_amount = retained
                payment.released_at = now
            else:
                payment.status = Payment.Status.REFUNDED
                payment.refunded_amount = amount
                payment.provider_payout_amount = Decimal("0.00")
                payment.released_at = now
        elif paid:
            # Provider cancellation (or provider-fault cancellation): full refund.
            payment.status = Payment.Status.REFUNDED
            payment.refunded_amount = amount
            payment.provider_payout_amount = Decimal("0.00")
            payment.released_at = now
        else:
            payment.status = Payment.Status.CANCELLED
            payment.refunded_amount = Decimal("0.00")
            payment.provider_payout_amount = Decimal("0.00")
        payment.save(
            update_fields=[
                "status",
                "refunded_amount",
                "provider_payout_amount",
                "released_at",
            ]
        )

        booking.status = Booking.Status.CANCELLED
        booking.cancelled_by = (
            Booking.Party.SYSTEM
            if payment_timeout
            else (
                actor_side
                if actor_side in Booking.Party.values
                else Booking.Party.SYSTEM
            )
        )
        booking.cancelled_at = now
        booking.save(update_fields=["status", "cancelled_by", "cancelled_at"])
        booking.schedule_proposals.filter(
            status=ScheduleProposal.Status.PENDING
        ).update(status=ScheduleProposal.Status.SUPERSEDED, responded_at=now)

        _mark_accepted_bid_cancelled(booking.bid_id)

        if service_request.kind == ServiceRequest.Kind.VISIT:
            _record_request_status(
                service_request, ServiceRequest.Status.CANCELLED, actor
            )
        elif payment_timeout:
            _reopen_public_service(service_request, actor, now)
        elif actor_side == Bid.Side.PROVIDER and not from_public_service:
            _reopen_public_service(service_request, actor, now)
        elif actor_side == Bid.Side.CLIENT and not from_public_service:
            _record_request_status(
                service_request, ServiceRequest.Status.CANCELLED, actor
            )
            cancel_unfinished_visits(service_request, actor, now=now)

        if paid and payment.status == Payment.Status.PARTIALLY_REFUNDED:
            title = "Booking cancelled with late-cancellation fee"
            body = (
                f"Booking {booking.id} was cancelled. "
                f"Refunded {payment.refunded_amount}; retained {payment.provider_payout_amount}."
            )
        else:
            title = "Booking cancelled"
            body = f"Booking {booking.id} was cancelled."

        cancellation_data = {
            "booking_id": booking.id,
            "service_request_id": service_request.id,
            "provider_id": booking.bid.provider_id,
            "refunded_amount": str(payment.refunded_amount),
            "provider_payout_amount": str(payment.provider_payout_amount),
        }
        notify(
            service_request.client,
            Notification.Type.BOOKING_CANCELLED,
            data=cancellation_data,
            dedup_key=f"booking_cancelled:{booking.id}",
            title=(
                "Booking cancelled by provider"
                if actor_side == Bid.Side.PROVIDER
                else title
            ),
            body=body,
        )
        notify_provider_admins(
            booking.bid.provider_id,
            Notification.Type.BOOKING_CANCELLED,
            data=cancellation_data,
            dedup_key=f"booking_cancelled:{booking.id}",
            title=title,
            body=body,
        )
    return booking


def refund_booking(booking, *, actor=None, reason="denied", now=None):
    """Refund a held payment after denial or confirmation timeout."""

    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        if booking.status not in (
            Booking.Status.AWAITING_CONFIRMATION,
            Booking.Status.SCHEDULED,
        ):
            raise BookingTransitionError("this booking cannot be refunded.")
        service_request = booking.service_request
        payment = _latest_payment(booking)
        amount = _money(payment.amount)
        if payment.status == Payment.Status.HELD:
            payment.status = Payment.Status.REFUNDED
            payment.refunded_amount = amount
            payment.provider_payout_amount = Decimal("0.00")
            payment.released_at = now
            payment.save(
                update_fields=[
                    "status",
                    "refunded_amount",
                    "provider_payout_amount",
                    "released_at",
                ]
            )
        else:
            payment.status = Payment.Status.CANCELLED
            payment.save(update_fields=["status"])

        booking.status = Booking.Status.REFUNDED
        booking.cancelled_by = (
            Booking.Party.CLIENT if reason == "denied" else Booking.Party.SYSTEM
        )
        booking.cancelled_at = now
        booking.save(update_fields=["status", "cancelled_by", "cancelled_at"])
        booking.schedule_proposals.filter(
            status=ScheduleProposal.Status.PENDING
        ).update(status=ScheduleProposal.Status.SUPERSEDED, responded_at=now)

        _mark_accepted_bid_cancelled(booking.bid_id)

        if service_request.kind == ServiceRequest.Kind.VISIT:
            _record_request_status(
                service_request, ServiceRequest.Status.CANCELLED, actor
            )
        else:
            _reopen_public_service(service_request, actor, now)
        _notify_booking_both(
            booking,
            Notification.Type.BOOKING_REFUNDED,
            "Booking refunded",
            f"Booking {booking.id} was refunded ({reason.replace('_', ' ')}).",
            data={"reason": reason},
        )
    return booking


def release_booking(booking, *, actor=None, now=None):
    """Confirm completion, release the payment to the Provider and start warranty."""

    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        if booking.status != Booking.Status.AWAITING_CONFIRMATION:
            raise BookingTransitionError(
                "confirmation is only allowed while the confirmation window is open."
            )
        window = confirmation_window(booking)
        if window is None or now < window[0] or now >= window[1]:
            raise BookingTransitionError(
                "confirmation is only allowed within the confirmation window."
            )
        service_request = booking.service_request
        payment = _latest_payment(booking)
        amount = _money(payment.amount)
        if payment.status != Payment.Status.HELD:
            raise BookingTransitionError("the booking payment is not held.")
        payment.status = Payment.Status.RELEASED
        payment.provider_payout_amount = amount
        payment.refunded_amount = Decimal("0.00")
        payment.released_at = now
        payment.save(
            update_fields=[
                "status",
                "provider_payout_amount",
                "refunded_amount",
                "released_at",
            ]
        )

        booking.status = Booking.Status.COMPLETED
        if booking.warranty_days:
            booking.warranty_expires_at = now + timedelta(days=booking.warranty_days)
        booking.save(update_fields=["status", "warranty_expires_at"])
        _record_request_status(
            service_request, ServiceRequest.Status.COMPLETED, actor
        )
        _notify_booking_completion_confirmed(booking, service_request)
    return booking


def _notify_booking_completion_confirmed(booking, service_request):
    payload = {
        "booking_id": booking.id,
        "service_request_id": service_request.id,
        "provider_id": booking.bid.provider_id,
    }
    title = "Booking completion confirmed"
    body = (
        f"The client confirmed completion of booking {booking.id} "
        f"for {service_request.title}."
    )
    notify(
        service_request.client,
        Notification.Type.BOOKING_COMPLETION_CONFIRMED,
        data=payload,
        dedup_key=f"booking_completion_confirmed:{booking.id}",
        title=title,
        body=body,
    )
    notify_provider_admins(
        booking.bid.provider_id,
        Notification.Type.BOOKING_COMPLETION_CONFIRMED,
        data=payload,
        dedup_key=f"booking_completion_confirmed:{booking.id}",
        title=title,
        body=body,
    )


def pay_booking(booking, *, actor, now=None):
    """Simulate a successful payment and move the booking to awaiting schedule."""

    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        if booking.status != Booking.Status.AWAITING_PAYMENT:
            raise BookingTransitionError("this booking is not awaiting payment.")
        payment = _latest_payment(booking)
        if payment.status != Payment.Status.PENDING:
            raise BookingTransitionError("this booking payment has already been processed.")
        payment.status = Payment.Status.HELD
        payment.paid_at = now
        payment.payment_provider_reference = f"SIM-{uuid4().hex[:16].upper()}"
        payment.refunded_amount = Decimal("0.00")
        payment.provider_payout_amount = Decimal("0.00")
        payment.save(
            update_fields=[
                "status",
                "paid_at",
                "payment_provider_reference",
                "refunded_amount",
                "provider_payout_amount",
            ]
        )
        booking.status = Booking.Status.AWAITING_SCHEDULE
        booking.save(update_fields=["status"])
        paid_data = {
            "booking_id": booking.id,
            "service_request_id": booking.service_request_id,
            "provider_id": booking.bid.provider_id,
            "amount": str(payment.amount),
        }
        notify(
            booking.service_request.client,
            Notification.Type.BOOKING_PAID,
            data=paid_data,
            dedup_key=f"booking_paid:{booking.id}",
            title="Booking paid",
            body=f"The payment for booking {booking.id} was received.",
        )
        notify_provider_admins(
            booking.bid.provider_id,
            Notification.Type.BOOKING_PAID,
            data=paid_data,
            dedup_key=f"booking_paid:{booking.id}",
            title="Booking paid",
            body=f"The client paid for booking {booking.id}.",
        )
    return booking, payment


def create_schedule_proposal(booking, *, actor, side, proposed_start, now=None):
    """Create a pending schedule proposal without changing the current schedule."""

    now = now or timezone.now()
    if proposed_start is None:
        raise BookingValidationError("proposed_start is required.")
    if proposed_start <= now:
        raise BookingValidationError("proposed_start must be in the future.")
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        if booking.status not in (
            Booking.Status.AWAITING_SCHEDULE,
            Booking.Status.SCHEDULED,
        ):
            raise BookingTransitionError(
                "schedule proposals require a paid booking before execution starts."
            )
        if booking.start_datetime is not None:
            if now >= booking.start_datetime:
                raise BookingTransitionError(
                    "schedule changes are not allowed after execution starts."
                )
            if proposed_start >= booking.start_datetime:
                raise BookingValidationError(
                    "proposed_start must be before the current agreed start."
                )
        booking.schedule_proposals.filter(
            status=ScheduleProposal.Status.PENDING,
            proposed_start__lte=now,
        ).update(status=ScheduleProposal.Status.EXPIRED, responded_at=now)
        booking.schedule_proposals.filter(
            status=ScheduleProposal.Status.PENDING
        ).update(status=ScheduleProposal.Status.SUPERSEDED, responded_at=now)
        proposal = ScheduleProposal.objects.create(
            booking=booking,
            proposed_start=proposed_start,
            proposed_by=actor,
            side=side,
            status=ScheduleProposal.Status.PENDING,
        )
        if side == Bid.Side.CLIENT:
            notify_provider_admins(
                booking.bid.provider_id,
                Notification.Type.SCHEDULE_PROPOSED,
                data={
                    "booking_id": booking.id,
                    "schedule_proposal_id": proposal.id,
                    "service_request_id": booking.service_request_id,
                },
                dedup_key=f"schedule_proposed:{proposal.id}",
                title="New schedule proposal",
                body=f"The client proposed a new schedule for booking {booking.id}.",
            )
        else:
            notify(
                booking.service_request.client,
                Notification.Type.SCHEDULE_PROPOSED,
                data={
                    "booking_id": booking.id,
                    "schedule_proposal_id": proposal.id,
                    "service_request_id": booking.service_request_id,
                },
                dedup_key=f"schedule_proposed:{proposal.id}",
                title="New schedule proposal",
                body=f"The provider proposed a new schedule for booking {booking.id}.",
            )
    return proposal


def respond_schedule_proposal(proposal, *, actor, side, accept, now=None):
    """Accept or reject a pending schedule proposal on behalf of the opposite side."""

    now = now or timezone.now()
    expired = False
    with transaction.atomic():
        proposal = (
            ScheduleProposal.objects.select_for_update(of=("self",))
            .select_related(
                "booking",
                "booking__service_request",
                "booking__service_request__client",
                "booking__bid",
                "booking__bid__provider",
            )
            .get(pk=proposal.pk)
        )
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=proposal.booking_id)
        )
        proposal.booking = booking
        if proposal.status != ScheduleProposal.Status.PENDING:
            raise BookingTransitionError("only a pending schedule proposal can be answered.")
        if proposal.proposed_start <= now:
            proposal.status = ScheduleProposal.Status.EXPIRED
            proposal.responded_at = now
            proposal.save(update_fields=["status", "responded_at"])
            expired = True
        elif side == proposal.side:
            raise BookingTransitionError(
                "only the opposite party may respond to a schedule proposal."
            )
        elif booking.status not in (
            Booking.Status.AWAITING_SCHEDULE,
            Booking.Status.SCHEDULED,
        ):
            raise BookingTransitionError("this booking cannot be rescheduled.")
        elif booking.start_datetime is not None and now >= booking.start_datetime:
            raise BookingTransitionError(
                "schedule changes are not allowed after execution starts."
            )
        elif not accept:
            proposal.status = ScheduleProposal.Status.REJECTED
            proposal.responded_at = now
            proposal.save(update_fields=["status", "responded_at"])
            _notify_schedule_response(
                proposal,
                booking,
                Notification.Type.SCHEDULE_REJECTED,
                "Schedule proposal rejected",
                f"A schedule proposal for booking {booking.id} was rejected.",
            )
        else:
            if (
                booking.start_datetime is not None
                and proposal.proposed_start >= booking.start_datetime
            ):
                raise BookingValidationError(
                    "proposed_start must be before the current agreed start."
                )
            proposal.status = ScheduleProposal.Status.ACCEPTED
            proposal.responded_at = now
            proposal.save(update_fields=["status", "responded_at"])
            booking.start_datetime = proposal.proposed_start
            booking.end_datetime = proposal.proposed_start + _booking_duration(booking)
            booking.status = Booking.Status.SCHEDULED
            booking.save(update_fields=["start_datetime", "end_datetime", "status"])
            booking.schedule_proposals.filter(
                status=ScheduleProposal.Status.PENDING
            ).exclude(pk=proposal.pk).update(
                status=ScheduleProposal.Status.SUPERSEDED,
                responded_at=now,
            )
            _notify_schedule_response(
                proposal,
                booking,
                Notification.Type.SCHEDULE_ACCEPTED,
                "Schedule proposal accepted",
                f"The schedule for booking {booking.id} was accepted.",
            )
    if expired:
        raise BookingTransitionError("this schedule proposal has expired.")
    return proposal


def _notify_schedule_response(proposal, booking, notification_type, title, body):
    payload = {
        "booking_id": booking.id,
        "schedule_proposal_id": proposal.id,
        "service_request_id": booking.service_request_id,
    }
    dedup_key = f"{notification_type}:{proposal.id}"
    if notification_type == Notification.Type.SCHEDULE_ACCEPTED or proposal.side == Bid.Side.CLIENT:
        notify(
            booking.service_request.client,
            notification_type,
            data=payload,
            dedup_key=dedup_key,
            title=title,
            body=body,
        )
    if notification_type == Notification.Type.SCHEDULE_ACCEPTED or proposal.side != Bid.Side.CLIENT:
        notify_provider_admins(
            booking.bid.provider_id,
            notification_type,
            data=payload,
            dedup_key=dedup_key,
            title=title,
            body=body,
        )

def _expire_pending_schedule_proposals(now=None):
    now = now or timezone.now()
    ScheduleProposal.objects.filter(
        status=ScheduleProposal.Status.PENDING,
        proposed_start__lte=now,
    ).update(status=ScheduleProposal.Status.EXPIRED, responded_at=now)


def refresh_booking_deadlines(booking, now=None):
    """Apply time-based booking transitions (lazy equivalent of the command)."""

    now = now or timezone.now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related(
                "service_request",
                "service_request__client",
                "bid",
                "bid__provider",
            )
            .get(pk=booking.pk)
        )
        booking.schedule_proposals.filter(
            status=ScheduleProposal.Status.PENDING,
            proposed_start__lte=now,
        ).update(status=ScheduleProposal.Status.EXPIRED, responded_at=now)

        if (
            booking.status == Booking.Status.AWAITING_PAYMENT
            and booking.created_at + payment_timeout() <= now
        ):
            booking = cancel_booking(
                booking,
                None,
                Bid.Side.CLIENT,
                now=now,
                apply_late_penalty=False,
                payment_timeout=True,
            )
            return booking

        if booking.status == Booking.Status.SCHEDULED:
            window = confirmation_window(booking)
            if window is not None and now >= window[0]:
                booking.status = Booking.Status.AWAITING_CONFIRMATION
                booking.save(update_fields=["status"])
                _notify_booking_both(
                    booking,
                    Notification.Type.BOOKING_AWAITING_CONFIRMATION,
                    "Confirmation window open",
                    f"Confirmation for booking {booking.id} is now open.",
                    dedup_suffix="open",
                    provider_email=False,
                )

        if booking.status == Booking.Status.AWAITING_CONFIRMATION:
            window = confirmation_window(booking)
            if window is not None and now >= window[1]:
                booking = refund_booking(booking, reason="timeout", now=now)
    return booking


def process_booking_deadlines(now=None):
    """Periodic worker: expire proposals, cancel unpaid bookings, open/close windows."""

    now = now or timezone.now()
    _expire_pending_schedule_proposals(now)
    booking_ids = list(
        Booking.objects.exclude(
            status__in=[
                Booking.Status.COMPLETED,
                Booking.Status.REFUNDED,
                Booking.Status.CANCELLED,
            ]
        ).values_list("id", flat=True)
    )
    processed = []
    for booking_id in booking_ids:
        booking = Booking.objects.filter(pk=booking_id).first()
        if booking is None:
            continue
        processed.append(refresh_booking_deadlines(booking, now=now))
    return processed


def cancel_unfinished_visits(public_service, actor=None, *, now=None, exclude_visit_id=None):
    """Cancel open/awarded Visits linked to a PublicService.

    Already-paid Visit bookings are refunded using the late-cancellation rule
    (10% retention to that Visit's Provider when inside the 24h window). If the
    confirmation window has already opened, the normal confirmation/refund flow
    is left untouched.
    """

    now = now or timezone.now()
    visits = list(
        Visit.objects.filter(
            origin_request_id=public_service.pk,
            status__in=[
                ServiceRequest.Status.OPEN,
                ServiceRequest.Status.AWARDED,
            ],
        ).select_related("client", "provider")
    )
    cancelled = []
    for visit in visits:
        if exclude_visit_id and visit.pk == exclude_visit_id:
            continue
        booking = (
            Booking.objects.filter(service_request=visit)
            .exclude(status=Booking.Status.CANCELLED)
            .order_by("-id")
            .first()
        )
        if booking is not None and booking.status == Booking.Status.COMPLETED:
            continue
        if booking is not None and booking.status not in (
            Booking.Status.CANCELLED,
            Booking.Status.REFUNDED,
        ):
            # Advance deadline-driven transitions (e.g. an already-open
            # confirmation window or an expired payment timeout) before deciding
            # whether this Visit follows the normal confirmation/refund flow.
            booking = refresh_booking_deadlines(booking, now=now)
            if booking.status == Booking.Status.REFUNDED:
                continue
            if booking.status == Booking.Status.CANCELLED:
                pass
            elif booking.status == Booking.Status.COMPLETED:
                continue
            else:
                window = confirmation_window(booking)
                if window is not None and now >= window[0]:
                    # Confirmation window already opened: follow normal flow.
                    continue
                if booking.start_datetime is not None and now >= booking.start_datetime:
                    continue
                try:
                    cancel_booking(
                        booking,
                        actor,
                        Bid.Side.CLIENT,
                        now=now,
                        from_public_service=True,
                        apply_late_penalty=True,
                    )
                    cancelled.append(visit)
                    continue
                except BookingTransitionError:
                    pass
        elif booking is not None and booking.status == Booking.Status.REFUNDED:
            continue
        # Open visit or awarded without unfinished booking: terminate it.
        _record_request_status(visit, ServiceRequest.Status.CANCELLED, actor)
        visit.bids.filter(
            status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
        ).update(status=Bid.Status.REJECTED)
        visit.bids.filter(status=Bid.Status.ACCEPTED).update(
            status=Bid.Status.CANCELLED
        )
        cancelled.append(visit)
    return cancelled
