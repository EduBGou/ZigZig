"""Warranty claim views and notifications."""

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
from ..models import (
    Booking,
    Notification,
    ProviderAdmin,
    WarrantyClaim,
    WarrantyClaimAttachment,
)
from ..services.notifications import notify
from .helpers import _attachment_files, _is_provider_admin


def _is_booking_client(user, booking):
    return booking.service_request.client_id == user.id


def _is_booking_provider_admin(user, booking):
    return _is_provider_admin(user, booking.bid.provider)


def _claim_queryset():
    return WarrantyClaim.objects.select_related(
        "booking__service_request",
        "booking__bid__provider",
        "client",
    ).prefetch_related("attachments")


def _serialize_claim(claim, request=None, status_code=status.HTTP_200_OK):
    return Response(
        serializers.WarrantyClaimSerializer(
            claim, context={"request": request} if request else {}
        ).data,
        status=status_code,
    )


def _notify_warranty_claim(
    claim,
    actor,
    notification_type,
    title,
    message,
    *,
    notify_both=False,
):
    """Notify the other party (or both during resolution) about a claim event."""

    booking = claim.booking
    client_id = booking.service_request.client_id
    provider = booking.bid.provider
    provider_admin_ids = list(
        ProviderAdmin.objects.filter(provider=provider)
        .values_list("user_id", flat=True)
        .distinct()
    )
    if notify_both:
        recipient_ids = [client_id, *provider_admin_ids]
    elif actor.id == client_id:
        recipient_ids = provider_admin_ids
    else:
        recipient_ids = [client_id]

    seen = set()
    for recipient_id in recipient_ids:
        if not recipient_id or recipient_id in seen:
            continue
        seen.add(recipient_id)
        notify(
            recipient_id,
            notification_type,
            data={
                "warranty_claim_id": claim.id,
                "booking_id": booking.id,
                "service_request_id": booking.service_request_id,
                "provider_id": provider.id,
                "status": claim.status,
            },
            dedup_key=f"warranty_claim:{notification_type}:{claim.id}:{recipient_id}",
            title=title,
            body=message,
        )


def _apply_claim_attachments(request, claim):
    files = _attachment_files(request)
    if not files:
        return False

    captions = []
    if hasattr(request.data, "getlist"):
        captions = request.data.getlist("attachment_captions") or request.data.getlist(
            "captions"
        )
    for index, uploaded in enumerate(files):
        WarrantyClaimAttachment.objects.create(
            warranty_claim=claim,
            file=uploaded,
            caption=captions[index] if index < len(captions) else "",
        )
    return True


@extend_schema(
    methods=["GET"],
    tags=["Service requests"],
    summary="List warranty claims for a booking",
    description="Visible to the booking's Client and the booking's Provider Admins.",
    responses={
        200: serializers.WarrantyClaimSerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["POST"],
    tags=["Service requests"],
    summary="Open a warranty claim on a booking",
    description=(
        "Only the booking's Client can open a claim. The booking must be an "
        "execution booking in `completed` status with an active warranty. "
        "Supports multipart attachments."
    ),
    request=serializers.WarrantyClaimWriteSerializer,
    responses={
        201: serializers.WarrantyClaimSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def booking_warranty_claims(request, id):
    booking = get_object_or_404(
        Booking.objects.select_related(
            "service_request__client", "bid__provider"
        ),
        pk=id,
    )
    is_client = _is_booking_client(request.user, booking)
    is_provider_admin = _is_booking_provider_admin(request.user, booking)
    if not is_client and not is_provider_admin:
        raise PermissionDenied("you cannot access this booking's warranty claims.")

    if request.method == "GET":
        claims = _claim_queryset().filter(booking=booking)
        return Response(
            serializers.WarrantyClaimSerializer(
                claims, many=True, context={"request": request}
            ).data
        )

    if not is_client:
        raise PermissionDenied("only the booking's client can open a warranty claim.")

    if booking.kind != Booking.Kind.EXECUTION:
        return Response(
            {"detail": "warranty claims are only available for execution bookings."},
            status=status.HTTP_409_CONFLICT,
        )
    if booking.status != Booking.Status.COMPLETED:
        return Response(
            {"detail": "warranty claims can only be opened on completed bookings."},
            status=status.HTTP_409_CONFLICT,
        )
    if not booking.has_active_warranty:
        return Response(
            {"detail": "this booking has no active warranty."},
            status=status.HTTP_409_CONFLICT,
        )

    serializer = serializers.WarrantyClaimWriteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    with transaction.atomic():
        claim = WarrantyClaim.objects.create(
            booking=booking,
            client=request.user,
            description=serializer.validated_data["description"],
        )
        _apply_claim_attachments(request, claim)
        _notify_warranty_claim(
            claim,
            request.user,
            Notification.Type.WARRANTY_CLAIM_OPENED,
            "New warranty claim",
            f"A warranty claim was opened on booking {booking.id}.",
        )

    claim = _claim_queryset().get(pk=claim.pk)
    return _serialize_claim(claim, request, status_code=status.HTTP_201_CREATED)


@extend_schema(
    tags=["Service requests"],
    summary="Retrieve a warranty claim",
    description=(
        "Visible to the claim's Client and the booking's Provider Admins. "
        "Includes claim attachments."
    ),
    responses={
        200: serializers.WarrantyClaimSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def warranty_claim_detail(request, id):
    claim = get_object_or_404(_claim_queryset(), pk=id)
    if not (
        _is_booking_client(request.user, claim.booking)
        or _is_booking_provider_admin(request.user, claim.booking)
    ):
        raise PermissionDenied("you cannot view this warranty claim.")
    return _serialize_claim(claim, request)


@extend_schema(
    tags=["Service requests"],
    summary="Respond to a warranty claim",
    description=(
        "Only a Provider Admin of the booking's Provider can respond. Sets "
        "`provider_response` and moves the claim to `under_review`."
    ),
    request=serializers.WarrantyClaimRespondSerializer,
    responses={
        200: serializers.WarrantyClaimSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def warranty_claim_respond(request, id):
    claim = get_object_or_404(_claim_queryset(), pk=id)
    if not _is_booking_provider_admin(request.user, claim.booking):
        raise PermissionDenied("only the booking's provider admins can respond.")

    if claim.status in [
        WarrantyClaim.Status.RESOLVED,
        WarrantyClaim.Status.REJECTED,
    ]:
        return Response(
            {"detail": "this warranty claim is already closed."},
            status=status.HTTP_409_CONFLICT,
        )

    serializer = serializers.WarrantyClaimRespondSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    if not str(serializer.validated_data.get("provider_response", "")).strip():
        return Response(
            {"provider_response": ["This field may not be blank."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    with transaction.atomic():
        claim.provider_response = serializer.validated_data["provider_response"]
        claim.status = WarrantyClaim.Status.UNDER_REVIEW
        claim.save(update_fields=["provider_response", "status"])
        _notify_warranty_claim(
            claim,
            request.user,
            Notification.Type.WARRANTY_CLAIM_RESPONDED,
            "Warranty claim updated",
            f"The provider responded to warranty claim {claim.id}.",
        )

    claim = _claim_queryset().get(pk=claim.pk)
    return _serialize_claim(claim, request)


@extend_schema(
    tags=["Service requests"],
    summary="Resolve or reject a warranty claim",
    description=(
        "Booking participants may resolve the claim after the Provider has "
        "responded. Sets `resolution`, `resolved_at` and status `resolved` or "
        "`rejected`."
    ),
    request=serializers.WarrantyClaimResolveSerializer,
    responses={
        200: serializers.WarrantyClaimSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def warranty_claim_resolve(request, id):
    claim = get_object_or_404(_claim_queryset(), pk=id)
    if not (
        _is_booking_client(request.user, claim.booking)
        or _is_booking_provider_admin(request.user, claim.booking)
    ):
        raise PermissionDenied("you cannot resolve this warranty claim.")

    if claim.status != WarrantyClaim.Status.UNDER_REVIEW:
        return Response(
            {"detail": "the warranty claim must be under review before it can be resolved."},
            status=status.HTTP_409_CONFLICT,
        )

    serializer = serializers.WarrantyClaimResolveSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    outcome = data.get("status")
    if not outcome:
        if data.get("rejected"):
            outcome = WarrantyClaim.Status.REJECTED
        elif data.get("resolved") is False:
            outcome = WarrantyClaim.Status.REJECTED
        else:
            outcome = WarrantyClaim.Status.RESOLVED

    resolution = data.get("resolution", "")
    if not str(resolution).strip():
        return Response(
            {"resolution": ["This field may not be blank."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    with transaction.atomic():
        claim.resolution = resolution
        claim.status = outcome
        claim.resolved_at = timezone.now()
        claim.save(update_fields=["resolution", "status", "resolved_at"])
        if outcome == WarrantyClaim.Status.REJECTED:
            notification_type = Notification.Type.WARRANTY_CLAIM_REJECTED
            title = "Warranty claim rejected"
        else:
            notification_type = Notification.Type.WARRANTY_CLAIM_RESOLVED
            title = "Warranty claim resolved"
        _notify_warranty_claim(
            claim,
            request.user,
            notification_type,
            title,
            f"Warranty claim {claim.id} was {outcome}.",
            notify_both=True,
        )

    claim = _claim_queryset().get(pk=claim.pk)
    return _serialize_claim(claim, request)
