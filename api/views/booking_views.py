"""Booking payment, scheduling, confirmation, cancellation and warranty-start views."""

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import Bid, Booking, Payment, ScheduleProposal
from ..services.bookings import (
    BookingTransitionError,
    BookingValidationError,
    cancel_booking,
    create_schedule_proposal,
    pay_booking,
    refresh_booking_deadlines,
    refund_booking,
    release_booking,
    respond_schedule_proposal,
)
from .helpers import _is_provider_admin


def _booking_queryset():
    return Booking.objects.select_related(
        "service_request",
        "service_request__client",
        "bid",
        "bid__provider",
        "bid__service_request",
    ).prefetch_related(
        "payments__provider",
        "payments__client",
        "schedule_proposals__proposed_by",
    )


def _is_booking_participant(user, booking):
    return booking.service_request.client_id == user.id or _is_provider_admin(
        user, booking.bid.provider
    )


def _booking_side(user, booking):
    if booking.service_request.client_id == user.id:
        return Bid.Side.CLIENT
    if _is_provider_admin(user, booking.bid.provider):
        return Bid.Side.PROVIDER
    raise PermissionDenied("you cannot access this booking.")


def _booking_response(booking, status_code=status.HTTP_200_OK):
    booking = _booking_queryset().get(pk=booking.pk)
    return Response(
        serializers.BookingSerializer(booking).data, status=status_code
    )


def _conflict(detail):
    return Response({"detail": detail}, status=status.HTTP_409_CONFLICT)


@extend_schema(
    tags=["Bookings"],
    summary="List bookings",
    description="Bookings where the authenticated user is the Client or a Provider Admin.",
    responses={200: serializers.BookingSerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def bookings(request):
    queryset = (
        _booking_queryset()
        .filter(
            Q(service_request__client=request.user)
            | Q(bid__provider__admins__user=request.user)
        )
        .distinct()
    )
    for booking in list(queryset):
        refresh_booking_deadlines(booking)
    queryset = (
        _booking_queryset()
        .filter(pk__in=[booking.pk for booking in queryset])
        .order_by("-created_at")
    )
    return Response(serializers.BookingSerializer(queryset, many=True).data)


@extend_schema(
    tags=["Bookings"],
    summary="Retrieve a booking",
    responses={
        200: serializers.BookingSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def booking_detail(request, id):
    booking = get_object_or_404(_booking_queryset(), pk=id)
    if not _is_booking_participant(request.user, booking):
        raise PermissionDenied("you cannot view this booking.")
    refresh_booking_deadlines(booking)
    return _booking_response(booking)


@extend_schema(
    tags=["Bookings"],
    summary="Cancel a booking",
    description=(
        "Either party may cancel before the confirmation window opens or execution "
        "starts. A Client cancelling less than the configured late window (24h by "
        "default) before the agreed start receives a 90% refund and the Provider "
        "retains the 10% penalty; advance Client cancellation or Provider "
        "cancellation refunds 100%. No agreed schedule always refunds 100%. "
        "Provider cancellation or a non-attendance refund returns the PublicService "
        "to `open` when not expired."
    ),
    request=None,
    responses={
        200: serializers.BookingSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_cancel(request, id):
    with transaction.atomic():
        booking = get_object_or_404(
            _booking_queryset().select_for_update(of=("self",)), pk=id
        )
        side = _booking_side(request.user, booking)
        try:
            cancel_booking(booking, request.user, side)
        except BookingTransitionError as exc:
            return _conflict(str(exc))
    return _booking_response(booking)


@extend_schema(
    tags=["Bookings"],
    summary="Pay for an accepted bid",
    description=(
        "Client only. Simulates a successful payment: the Payment moves to "
        "`held`, funds are held by ZigZig, and the Booking moves to "
        "`awaiting_schedule`. Unpaid bookings are cancelled after the configured "
        "payment timeout (24h by default)."
    ),
    request=None,
    responses={
        200: serializers.BookingSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_pay(request, id):
    with transaction.atomic():
        booking = get_object_or_404(
            _booking_queryset().select_for_update(of=("self",)), pk=id
        )
        if booking.service_request.client_id != request.user.id:
            raise PermissionDenied("only the booking's client can pay for it.")
        refresh_booking_deadlines(booking)
        try:
            pay_booking(booking, actor=request.user)
        except BookingTransitionError as exc:
            return _conflict(str(exc))
    return _booking_response(booking)


@extend_schema(
    tags=["Bookings"],
    summary="List booking payments",
    responses={
        200: serializers.PaymentSerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def booking_payments(request, id):
    booking = get_object_or_404(_booking_queryset(), pk=id)
    if not _is_booking_participant(request.user, booking):
        raise PermissionDenied("you cannot view this booking's payments.")
    payments = booking.payments.select_related("client", "provider").all()
    return Response(serializers.PaymentSerializer(payments, many=True).data)


@extend_schema(
    tags=["Bookings"],
    summary="Retrieve a payment",
    responses={
        200: serializers.PaymentSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def payment_detail(request, id):
    payment = get_object_or_404(
        Payment.objects.select_related(
            "booking__service_request",
            "booking__bid__provider",
            "client",
            "provider",
        ),
        pk=id,
    )
    booking = payment.booking
    if not (
        booking.service_request.client_id == request.user.id
        or _is_provider_admin(request.user, booking.bid.provider)
    ):
        raise PermissionDenied("you cannot view this payment.")
    return Response(serializers.PaymentSerializer(payment).data)


@extend_schema(
    methods=["GET"],
    tags=["Bookings"],
    summary="List a booking's schedule proposals",
    responses={
        200: serializers.ScheduleProposalSerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["POST"],
    tags=["Bookings"],
    summary="Propose a start date/time for a booking",
    description=(
        "Either party may propose a start date/time. Only `proposed_start` is "
        "sent; the end derives from the accepted Bid's `estimated_duration`. "
        "A proposal never changes the current agreed schedule until the opposite "
        "party accepts it. Schedule changes require a paid booking before the "
        "current agreed start, and the proposed start must be in the future and "
        "earlier than the current agreed start. Any older pending proposal is "
        "superseded."
    ),
    request=serializers.ScheduleProposalCreateSerializer,
    responses={
        201: serializers.ScheduleProposalSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def booking_schedule_proposals(request, id):
    booking = get_object_or_404(_booking_queryset(), pk=id)
    side = _booking_side(request.user, booking)

    if request.method == "GET":
        refresh_booking_deadlines(booking)
        proposals = booking.schedule_proposals.select_related(
            "proposed_by"
        ).all()
        return Response(
            serializers.ScheduleProposalSerializer(proposals, many=True).data
        )

    serializer = serializers.ScheduleProposalCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        proposal = create_schedule_proposal(
            booking,
            actor=request.user,
            side=side,
            proposed_start=serializer.validated_data["proposed_start"],
        )
    except BookingValidationError as exc:
        return Response(
            {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST
        )
    except BookingTransitionError as exc:
        return _conflict(str(exc))
    proposal = ScheduleProposal.objects.select_related("proposed_by").get(
        pk=proposal.pk
    )
    return Response(
        serializers.ScheduleProposalSerializer(proposal).data,
        status=status.HTTP_201_CREATED,
    )


@extend_schema(
    tags=["Bookings"],
    summary="Retrieve a schedule proposal",
    responses={
        200: serializers.ScheduleProposalSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def schedule_proposal_detail(request, id):
    proposal = get_object_or_404(
        ScheduleProposal.objects.select_related(
            "booking__service_request",
            "booking__bid__provider",
            "proposed_by",
        ),
        pk=id,
    )
    if not _is_booking_participant(request.user, proposal.booking):
        raise PermissionDenied("you cannot view this schedule proposal.")
    if (
        proposal.status == ScheduleProposal.Status.PENDING
        and proposal.proposed_start <= timezone.now()
    ):
        ScheduleProposal.objects.filter(pk=proposal.pk).update(
            status=ScheduleProposal.Status.EXPIRED,
            responded_at=timezone.now(),
        )
        proposal.status = ScheduleProposal.Status.EXPIRED
        proposal.responded_at = timezone.now()
    return Response(serializers.ScheduleProposalSerializer(proposal).data)


def _respond_schedule_proposal(request, id, accept):
    proposal = get_object_or_404(
        ScheduleProposal.objects.select_related(
            "booking__service_request",
            "booking__bid__provider",
            "proposed_by",
        ),
        pk=id,
    )
    side = _booking_side(request.user, proposal.booking)
    try:
        proposal = respond_schedule_proposal(
            proposal, actor=request.user, side=side, accept=accept
        )
    except BookingValidationError as exc:
        return Response(
            {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST
        )
    except BookingTransitionError as exc:
        return _conflict(str(exc))
    proposal = ScheduleProposal.objects.select_related("proposed_by").get(
        pk=proposal.pk
    )
    return Response(serializers.ScheduleProposalSerializer(proposal).data)


@extend_schema(
    tags=["Bookings"],
    summary="Accept a schedule proposal",
    description=(
        "Only the opposite party may accept a pending proposal. Acceptance sets "
        "the booking's agreed start and derives its end from the accepted Bid's "
        "estimated duration. Pending proposals expire when their proposed time "
        "arrives."
    ),
    request=None,
    responses={
        200: serializers.ScheduleProposalSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def schedule_proposal_accept(request, id):
    return _respond_schedule_proposal(request, id, True)


@extend_schema(
    tags=["Bookings"],
    summary="Reject a schedule proposal",
    description="Only the opposite party may reject a pending proposal. The current schedule stays unchanged.",
    request=None,
    responses={
        200: serializers.ScheduleProposalSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def schedule_proposal_reject(request, id):
    return _respond_schedule_proposal(request, id, False)


@extend_schema(
    tags=["Bookings"],
    summary="Report provider non-attendance",
    description=(
        "Client only. Valid during the confirmation window. Reports denial/"
        "non-attendance, refunds the Client in full and returns the PublicService "
        "to `open` when not expired."
    ),
    request=None,
    responses={
        200: serializers.BookingSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_report_issue(request, id):
    with transaction.atomic():
        booking = get_object_or_404(
            _booking_queryset().select_for_update(of=("self",)), pk=id
        )
        if booking.service_request.client_id != request.user.id:
            raise PermissionDenied("only the booking's client can report an issue.")
        now = timezone.now()
        booking = refresh_booking_deadlines(booking, now=now)
        if booking.status != Booking.Status.AWAITING_CONFIRMATION:
            return _conflict(
                "denial can only be reported while the confirmation window is open."
            )
        try:
            refund_booking(booking, actor=request.user, reason="denied", now=now)
        except BookingTransitionError as exc:
            return _conflict(str(exc))
    return _booking_response(booking)


@extend_schema(
    tags=["Bookings"],
    summary="Mark a booking complete for confirmation",
    description=(
        "Deprecated compatibility endpoint. Confirmation windows open "
        "automatically from the agreed schedule; the Client confirms attendance "
        "or performance inside that window via `confirm-completion`."
    ),
    request=None,
    responses={
        200: serializers.BookingSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_mark_complete(request, id):
    with transaction.atomic():
        booking = get_object_or_404(
            _booking_queryset().select_for_update(of=("self",)), pk=id
        )
        if not _is_provider_admin(request.user, booking.bid.provider):
            raise PermissionDenied(
                "only the booking's provider admins can mark it complete."
            )
        booking = refresh_booking_deadlines(booking, now=timezone.now())
        if booking.status != Booking.Status.AWAITING_CONFIRMATION:
            return _conflict(
                "confirmation windows open automatically from the agreed schedule."
            )
    return _booking_response(booking)


@extend_schema(
    tags=["Bookings"],
    summary="Confirm attendance and completion",
    description=(
        "Client only. Allowed only inside the confirmation window: for Visits "
        "the window opens at the agreed start and lasts 48h (configurable); for "
        "services it opens at agreed start + estimated duration and lasts 48h. "
        "Confirmation releases the held payment to the Provider and starts the "
        "warranty period. Timeout or denial refunds the Client."
    ),
    request=None,
    responses={
        200: serializers.BookingSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def booking_confirm_completion(request, id):
    with transaction.atomic():
        booking = get_object_or_404(
            _booking_queryset().select_for_update(of=("self",)), pk=id
        )
        if booking.service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the booking's client can confirm completion."
            )
        now = timezone.now()
        booking = refresh_booking_deadlines(booking, now=now)
        try:
            release_booking(booking, actor=request.user, now=now)
        except BookingTransitionError as exc:
            return _conflict(str(exc))
    return _booking_response(booking)
