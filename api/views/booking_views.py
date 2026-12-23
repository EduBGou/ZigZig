"""Booking views supporting completion confirmation and warranty period start."""

from datetime import timedelta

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
from ..models import Booking, Notification
from ..services.notifications import notify, notify_provider_admins
from .helpers import _is_provider_admin


def _booking_queryset():
    return Booking.objects.select_related(
        "service_request", "bid__provider", "bid__service_request", "quote"
    )


def _is_booking_participant(user, booking):
    return booking.service_request.client_id == user.id or _is_provider_admin(
        user, booking.bid.provider
    )


def _booking_response(booking, status_code=status.HTTP_200_OK):
    return Response(
        serializers.BookingSerializer(booking).data, status=status_code
    )


@extend_schema(
    tags=["Service requests"],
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
    return Response(serializers.BookingSerializer(queryset, many=True).data)


@extend_schema(
    tags=["Service requests"],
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
    return _booking_response(booking)


@extend_schema(
    tags=["Service requests"],
    summary="Cancel a booking",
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
        if booking.service_request.client_id != request.user.id:
            raise PermissionDenied("only the booking's client can cancel it.")
        if booking.status in [Booking.Status.COMPLETED, Booking.Status.CANCELLED]:
            return Response(
                {"detail": "this booking cannot be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        booking.status = Booking.Status.CANCELLED
        booking.save(update_fields=["status"])
    return _booking_response(booking)


@extend_schema(
    tags=["Service requests"],
    summary="Mark a booking as completed by the provider",
    description=(
        "Provider Admin only. Moves the booking to `awaiting_client_confirmation` "
        "so the Client can confirm completion."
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
        if booking.status in [Booking.Status.COMPLETED, Booking.Status.CANCELLED]:
            return Response(
                {"detail": "this booking cannot be marked complete."},
                status=status.HTTP_409_CONFLICT,
            )
        booking.status = Booking.Status.AWAITING_CLIENT_CONFIRMATION
        booking.save(update_fields=["status"])
        notify(
            booking.service_request.client,
            Notification.Type.BOOKING_MARKED_COMPLETE,
            data={
                "booking_id": booking.id,
                "service_request_id": booking.service_request_id,
                "provider_id": booking.bid.provider_id,
            },
            dedup_key=f"booking_marked_complete:{booking.id}",
            title="Booking marked complete",
            body=(
                f"{booking.bid.provider.name} marked booking {booking.id} "
                "as complete. Please confirm completion."
            ),
        )
    return _booking_response(booking)


@extend_schema(
    tags=["Service requests"],
    summary="Confirm booking completion",
    description=(
        "Client only. Marks the booking completed and, when a warranty was "
        "agreed, sets `warranty_expires_at` to now plus `warranty_days`."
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
        if booking.status == Booking.Status.CANCELLED:
            return Response(
                {"detail": "this booking cannot be completed."},
                status=status.HTTP_409_CONFLICT,
            )
        if booking.status == Booking.Status.COMPLETED:
            if booking.warranty_days and booking.warranty_expires_at is None:
                booking.warranty_expires_at = timezone.now() + timedelta(
                    days=booking.warranty_days
                )
                booking.save(update_fields=["warranty_expires_at"])
            return _booking_response(booking)
        now = timezone.now()
        booking.status = Booking.Status.COMPLETED
        if booking.warranty_days:
            booking.warranty_expires_at = now + timedelta(days=booking.warranty_days)
        booking.save(update_fields=["status", "warranty_expires_at"])
        notify_provider_admins(
            booking.bid.provider_id,
            Notification.Type.BOOKING_COMPLETION_CONFIRMED,
            data={
                "booking_id": booking.id,
                "service_request_id": booking.service_request_id,
                "provider_id": booking.bid.provider_id,
            },
            dedup_key=f"booking_completion_confirmed:{booking.id}",
            title="Booking completion confirmed",
            body=(
                f"The client confirmed completion of booking {booking.id} "
                f"for {booking.service_request.title}."
            ),
        )
    return _booking_response(booking)


@extend_schema(
    tags=["Service requests"],
    summary="Report an issue with a booking",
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
        if booking.status in [Booking.Status.COMPLETED, Booking.Status.CANCELLED]:
            return Response(
                {"detail": "this booking cannot be disputed."},
                status=status.HTTP_409_CONFLICT,
            )
        booking.status = Booking.Status.DISPUTED
        booking.save(update_fields=["status"])
    return _booking_response(booking)
