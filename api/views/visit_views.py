"""Visit listing, proposal, cancellation and bid-thread views."""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import (
    PermissionDenied,
    ValidationError as DRFValidationError,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import (
    Bid,
    Booking,
    Notification,
    RequestStatusHistory,
    ServiceRequest,
    Visit,
)
from ..services.bookings import (
    BookingTransitionError,
    cancel_booking,
)
from ..services.notifications import notify, notify_provider_admins
from ..services.service_requests import close_if_expired
from .bid_views import (
    _active_service_bid_exists,
    _pending_visit_exists,
    resolve_provider_for_user,
)
from .helpers import (
    _is_provider_admin,
    _record_status,
    _request_has_accepted_bid,
)


def _visit_queryset():
    return Visit.objects.select_related(
        "client", "service", "provider", "origin_request"
    ).prefetch_related(
        "attachments",
        "bids__provider",
        "bids__author",
        "bids__service_request",
        "bids__bookings",
    )


def _visit_visible_to(user, visit):
    return visit.client_id == user.id or _is_provider_admin(user, visit.provider)


def _visit_private_visible(user, visit):
    if visit.client_id == user.id:
        return True
    if not _is_provider_admin(user, visit.provider):
        return False
    if visit.status in (
        ServiceRequest.Status.CANCELLED,
        ServiceRequest.Status.EXPIRED,
    ):
        return False
    return (
        visit.bids.filter(
            status=Bid.Status.ACCEPTED,
            provider=visit.provider,
            bookings__isnull=False,
        )
        .exclude(
            bookings__status__in=[
                Booking.Status.CANCELLED,
                Booking.Status.REFUNDED,
            ]
        )
        .exists()
    )


def _serialize_visit(visit, user, *, include_private, include_bids=True):
    return serializers.ServiceRequestSerializer(
        visit,
        context={
            "include_private": include_private,
            "include_bids": include_bids,
        },
    ).data


def _visit_list_data(visits, user, *, include_bids=False):
    return [
        _serialize_visit(
            visit,
            user,
            include_private=_visit_private_visible(user, visit),
            include_bids=include_bids,
        )
        for visit in visits
    ]


def _visit_response(visit, user, status_code=status.HTTP_200_OK):
    visit = _visit_queryset().get(pk=visit.pk)
    data = _serialize_visit(
        visit,
        user,
        include_private=_visit_private_visible(user, visit),
        include_bids=True,
    )
    return Response(data, status=status_code)


def _parse_decimal(value, field_name):
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise DRFValidationError({field_name: "must be a number."})
    if not number.is_finite() or number < 0:
        raise DRFValidationError({field_name: "must be greater than or equal to 0."})
    return number


def _first_value(data, *names):
    for name in names:
        if name in data and data.get(name) not in (None, ""):
            return data.get(name)
    return None


def _propose_visit(request, source_id):
    provider = resolve_provider_for_user(request, request.data)
    data = request.data.copy()

    raw_price = _first_value(
        data,
        "price",
        "informed_value",
        "informed_price",
        "visit_value",
        "value",
    )
    if raw_price in (None, ""):
        raise DRFValidationError({"price": "the informed visit value is required."})
    bid_payload = {
        "provider": provider.id,
        "price": raw_price,
        "conditions": data.get("conditions", ""),
        "warranty_days": data.get("warranty_days"),
        "warranty_terms": data.get("warranty_terms", ""),
        "estimated_duration": data.get("estimated_duration"),
        "message": data.get("message", ""),
        "expires_at": data.get("expires_at"),
    }
    if bid_payload["warranty_days"] == "":
        bid_payload["warranty_days"] = None
    if bid_payload["estimated_duration"] == "":
        bid_payload["estimated_duration"] = None
    serializer = serializers.BidCreateSerializer(data=bid_payload)
    serializer.is_valid(raise_exception=True)
    validated = dict(serializer.validated_data)
    validated.pop("provider", None)

    estimated_service_value = _parse_decimal(
        _first_value(
            data,
            "estimated_service_value",
            "informative_service_value",
            "service_value_estimate",
            "informed_service_value",
        ),
        "estimated_service_value",
    )
    service_value_note = str(
        _first_value(
            data,
            "estimated_service_value_note",
            "service_value_note",
            "informational_note",
            "note",
            "observation",
        )
        or ""
    )

    with transaction.atomic():
        source = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)).select_related(
                "client", "service"
            ),
            pk=source_id,
        )
        close_if_expired(source, changed_by=request.user)
        if source.kind != ServiceRequest.Kind.PUBLIC_SERVICE:
            return Response(
                {"detail": "Visits cannot originate another Visit."},
                status=status.HTTP_409_CONFLICT,
            )
        if source.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this service request is not open for a Visit proposal."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(source):
            return Response(
                {"detail": "this service request has already been awarded."},
                status=status.HTTP_409_CONFLICT,
            )
        if not _is_provider_admin(request.user, provider):
            raise PermissionDenied("only provider admins can propose a Visit.")
        if _active_service_bid_exists(source, provider):
            return Response(
                {
                    "detail": (
                        "withdraw the active service bid before proposing a Visit."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if _pending_visit_exists(source, provider):
            return Response(
                {
                    "detail": (
                        "this provider already has a pending Visit for this request."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        title = str(data.get("title") or source.title).strip() or source.title
        description = str(data.get("description") or source.description)
        visit = Visit.objects.create(
            kind=ServiceRequest.Kind.VISIT,
            client=source.client,
            service=source.service,
            origin_request=source,
            provider=provider,
            title=title[:200],
            description=description,
            status=ServiceRequest.Status.OPEN,
            city=source.city,
            state=source.state,
            neighborhood=source.neighborhood,
            postal_code=source.postal_code,
            address_line=source.address_line,
            latitude=source.latitude,
            longitude=source.longitude,
            budget_min=source.budget_min,
            budget_max=source.budget_max,
            estimated_service_value=estimated_service_value,
            service_value_note=service_value_note,
            expires_at=source.expires_at,
            version=1,
        )
        bid = Bid.objects.create(
            service_request=visit,
            provider=provider,
            author=request.user,
            side=Bid.Side.PROVIDER,
            version=1,
            request_version=visit.version,
            status=Bid.Status.SUBMITTED,
            requires_review=False,
            **validated,
        )
        RequestStatusHistory.objects.create(
            service_request=visit,
            previous_status="",
            new_status=ServiceRequest.Status.OPEN,
            changed_by=request.user,
        )
        notify(
            visit.client,
            Notification.Type.VISIT_PROPOSED,
            data={
                "service_request_id": source.id,
                "origin_request_id": source.id,
                "visit_id": visit.id,
                "bid_id": bid.id,
                "provider_id": provider.id,
            },
            dedup_key=f"visit_proposed:{visit.id}",
            title="Visit proposed",
            body=f"{provider.name} proposed a Visit for {source.title}.",
        )
    return _visit_response(visit, request.user, status_code=status.HTTP_201_CREATED)


@extend_schema(
    methods=["GET"],
    tags=["Visits"],
    summary="List Visits visible to the authenticated user",
    parameters=[
        OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY),
        OpenApiParameter(
            "origin_request", OpenApiTypes.INT, OpenApiParameter.QUERY
        ),
    ],
    responses={200: serializers.ServiceRequestSerializer(many=True)},
)
@extend_schema(
    methods=["POST"],
    tags=["Visits"],
    summary="Propose a Visit from a PublicService",
    description=(
        "Provider Admins only. Atomically creates a private Visit for the "
        "PublicService's Client and a visit Bid carrying the informed visit value. "
        "The Provider must withdraw an active service Bid first and cannot have "
        "another pending Visit for the same PublicService."
    ),
    request=serializers.VisitProposalSerializer,
    responses={
        201: serializers.ServiceRequestSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def visits(request):
    if request.method == "POST":
        source_id = (
            request.data.get("origin_request")
            or request.data.get("service_request")
            or request.data.get("origin_request_id")
        )
        if not source_id:
            return Response(
                {"detail": "origin_request is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return _propose_visit(request, source_id)

    queryset = (
        _visit_queryset()
        .filter(
            Q(client=request.user) | Q(provider__admins__user=request.user)
        )
        .distinct()
    )
    request_status = request.query_params.get("status")
    if request_status:
        queryset = queryset.filter(status=request_status)
    origin = request.query_params.get("origin_request")
    if origin:
        queryset = queryset.filter(origin_request_id=origin)
    visits = list(queryset)
    for visit in visits:
        close_if_expired(visit, changed_by=request.user)
    visits = list(_visit_queryset().filter(pk__in=[visit.pk for visit in visits]))
    return Response(_visit_list_data(visits, request.user, include_bids=False))


@extend_schema(
    methods=["POST"],
    tags=["Visits"],
    summary="Propose a Visit from a PublicService",
    request=serializers.VisitProposalSerializer,
    responses={
        201: serializers.ServiceRequestSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["GET"],
    tags=["Visits"],
    summary="List Visits originating from a PublicService",
    responses={200: serializers.ServiceRequestSerializer(many=True)},
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def service_request_visits(request, id):
    if request.method == "POST":
        return _propose_visit(request, id)
    source = get_object_or_404(
        ServiceRequest.objects.select_related("client", "service"), pk=id
    )
    if source.kind != ServiceRequest.Kind.PUBLIC_SERVICE:
        return Response(
            {"detail": "Visits cannot originate another Visit."},
            status=status.HTTP_409_CONFLICT,
        )
    close_if_expired(source, changed_by=request.user)
    queryset = _visit_queryset().filter(origin_request_id=source.id)
    if source.client_id != request.user.id:
        queryset = queryset.filter(provider__admins__user=request.user).distinct()
    visits = list(queryset)
    for visit in visits:
        close_if_expired(visit, changed_by=request.user)
    visits = list(_visit_queryset().filter(pk__in=[visit.pk for visit in visits]))
    return Response(_visit_list_data(visits, request.user, include_bids=True))


@extend_schema(
    tags=["Visits"],
    summary="Retrieve a Visit",
    responses={
        200: serializers.ServiceRequestSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def visit_detail(request, id):
    visit = get_object_or_404(_visit_queryset(), pk=id)
    if not _visit_visible_to(request.user, visit):
        raise PermissionDenied("you cannot view this Visit.")
    close_if_expired(visit, changed_by=request.user)
    return _visit_response(visit, request.user)


@extend_schema(
    tags=["Visits"],
    summary="Cancel a Visit",
    description=(
        "The Visit's Client or Provider Admin can cancel a pending Visit. For an "
        "awarded Visit with an active booking this delegates to booking "
        "cancellation and its payment/refund rules."
    ),
    request=None,
    responses={
        200: serializers.ServiceRequestSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST", "DELETE"])
@permission_classes([IsAuthenticated])
def visit_cancel(request, id):
    visit = get_object_or_404(_visit_queryset(), pk=id)
    if not _visit_visible_to(request.user, visit):
        raise PermissionDenied("you cannot cancel this Visit.")
    side = (
        Bid.Side.CLIENT
        if visit.client_id == request.user.id
        else Bid.Side.PROVIDER
    )
    with transaction.atomic():
        visit = Visit.objects.select_for_update(of=("self",)).select_related(
            "client", "provider"
        ).get(pk=id)
        if visit.status in (
            ServiceRequest.Status.COMPLETED,
            ServiceRequest.Status.CANCELLED,
            ServiceRequest.Status.EXPIRED,
        ):
            return Response(
                {"detail": "this Visit cannot be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        if visit.status == ServiceRequest.Status.OPEN:
            previous = visit.status
            visit.status = ServiceRequest.Status.CANCELLED
            visit.save(update_fields=["status"])
            _record_status(
                visit,
                previous_status=previous,
                new_status=ServiceRequest.Status.CANCELLED,
                user=request.user,
            )
            visit.bids.filter(
                status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
            ).update(status=Bid.Status.CANCELLED)
            return _visit_response(visit, request.user)

        booking = (
            Booking.objects.filter(service_request=visit)
            .exclude(status__in=[Booking.Status.CANCELLED, Booking.Status.REFUNDED])
            .order_by("-id")
            .first()
        )
        if booking is None:
            previous = visit.status
            visit.status = ServiceRequest.Status.CANCELLED
            visit.save(update_fields=["status"])
            _record_status(
                visit,
                previous_status=previous,
                new_status=ServiceRequest.Status.CANCELLED,
                user=request.user,
            )
            visit.bids.filter(
                status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
            ).update(status=Bid.Status.CANCELLED)
            return _visit_response(visit, request.user)
        try:
            cancel_booking(booking, request.user, side)
        except BookingTransitionError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_409_CONFLICT
            )
    return _visit_response(visit, request.user)


@extend_schema(
    tags=["Visits"],
    summary="List a Visit's status history",
    responses={200: serializers.RequestStatusHistorySerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def visit_history(request, id):
    visit = get_object_or_404(
        Visit.objects.select_related("client", "provider"), pk=id
    )
    if not _visit_visible_to(request.user, visit):
        raise PermissionDenied("you cannot view this Visit's history.")
    history = visit.status_history.select_related("changed_by").all()
    return Response(
        serializers.RequestStatusHistorySerializer(history, many=True).data
    )


@extend_schema(
    methods=["GET"],
    tags=["Visits"],
    summary="List the bids on a Visit",
    responses={200: serializers.BidSerializer(many=True)},
)
@extend_schema(
    methods=["POST"],
    tags=["Visits"],
    summary="Reject direct service-bid submission on a Visit",
    description=(
        "Visits are created atomically with their visit Bid. Service bids cannot "
        "be submitted to a Visit; use the Bid negotiation endpoints instead."
    ),
    request=None,
    responses={
        200: serializers.BidSerializer(many=True),
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def visit_bids(request, id):
    visit = get_object_or_404(
        Visit.objects.select_related("client", "provider"), pk=id
    )
    if not _visit_visible_to(request.user, visit):
        raise PermissionDenied("you cannot access this Visit's bids.")
    if request.method == "POST":
        return Response(
            {
                "detail": (
                    "service bids cannot be submitted to a Visit; a Visit proposal "
                    "already creates its visit Bid."
                )
            },
            status=status.HTTP_409_CONFLICT,
        )
    bids_qs = visit.bids.select_related(
        "provider", "author", "service_request"
    ).prefetch_related("bookings")
    return Response(serializers.BidSerializer(bids_qs, many=True).data)
