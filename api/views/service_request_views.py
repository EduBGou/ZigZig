"""Service request creation, management and status history views."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import Bid, ServiceRequest
from ..services.bookings import cancel_unfinished_visits
from ..services.matching import match_service_request
from ..services.service_requests import close_if_expired, expire_overdue_requests
from .bid_views import _create_bid_for_request
from .helpers import (
    _apply_attachments,
    _get_owned_request,
    _is_awarded_provider,
    _mark_bids_for_review,
    _prepare_request_data,
    _record_status,
    _request_has_accepted_bid,
    _request_queryset,
    _request_response,
)


@extend_schema(
    methods=["GET"],
    tags=["Service requests"],
    summary="List the authenticated client's service requests",
    parameters=[
        OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY),
        OpenApiParameter(
            "service",
            OpenApiTypes.STR,
            OpenApiParameter.QUERY,
            description="Service id or exact service name.",
        ),
    ],
    responses=serializers.ServiceRequestSerializer(many=True),
)
@extend_schema(
    methods=["POST"],
    tags=["Service requests"],
    summary="Create a service request",
    description=(
        "Accepts JSON or multipart/form-data. Attachments may be sent as nested "
        "fields or as a JSON-encoded string in multipart requests. Defaults to "
        "an expiry 30 days from now when `expires_at` is omitted."
    ),
    request=serializers.ServiceRequestWriteSerializer,
    responses={
        201: serializers.ServiceRequestSerializer,
        400: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def service_requests(request):
    if request.method == "POST":
        serializer = serializers.ServiceRequestSerializer(
            data=_prepare_request_data(request)
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            service_request = serializer.save(client=request.user)
            _apply_attachments(request, service_request)
            _record_status(
                service_request,
                previous_status="",
                new_status=ServiceRequest.Status.OPEN,
                user=request.user,
            )
            close_if_expired(service_request, changed_by=request.user)
            if service_request.status == ServiceRequest.Status.OPEN:
                match_service_request(service_request)

        service_request = _request_queryset().get(pk=service_request.pk)
        return _request_response(
            service_request,
            include_private=True,
            include_bids=True,
            status_code=status.HTTP_201_CREATED,
        )

    expire_overdue_requests()
    queryset = _request_queryset().filter(
        client=request.user,
        kind=ServiceRequest.Kind.PUBLIC_SERVICE,
    )

    request_status = request.query_params.get("status")
    if request_status:
        queryset = queryset.filter(status=request_status)

    service = request.query_params.get("service")
    if service:
        if str(service).isdigit():
            queryset = queryset.filter(service_id=service)
        else:
            queryset = queryset.filter(service__name__iexact=service)

    serializer = serializers.ServiceRequestSerializer(
        queryset,
        many=True,
        context={"include_private": True, "include_bids": False},
    )
    return Response(serializer.data)


@extend_schema(
    methods=["GET"],
    tags=["Service requests"],
    summary="Retrieve one of the authenticated client's requests",
    description=(
        "Accessible to the request owner and to the awarded provider. Only the "
        "owner receives the received bids."
    ),
    responses={
        200: serializers.ServiceRequestSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["PATCH", "PUT"],
    tags=["Service requests"],
    summary="Edit an open service request",
    description=(
        "Only the owner can edit an open, unexpired request. Editing increments "
        "`version` and marks active bids as requiring provider review; bid "
        "contents are never rewritten."
    ),
    request=serializers.ServiceRequestWriteSerializer,
    responses={
        200: serializers.ServiceRequestSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["DELETE"],
    tags=["Service requests"],
    summary="Cancel a service request",
    description="Alias for `POST /service-requests/{id}/cancel`.",
    responses={
        200: serializers.ServiceRequestSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "PATCH", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def service_request_detail(request, id):
    if request.method in ("PATCH", "PUT") and str(
        request.data.get("status", "")
    ).lower() in ("cancelled", "canceled"):
        return _cancel_request(request, id)

    if request.method == "GET":
        service_request = get_object_or_404(_request_queryset(), pk=id)
        close_if_expired(service_request, changed_by=request.user)
        is_owner = service_request.client_id == request.user.id
        if not is_owner and not _is_awarded_provider(request.user, service_request):
            raise PermissionDenied(
                "only the client or the awarded provider can view this request."
            )
        return _request_response(
            service_request,
            include_private=True,
            include_bids=is_owner,
        )

    if request.method == "DELETE":
        return _cancel_request(request, id)

    with transaction.atomic():
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)).select_related(
                "client", "service"
            ),
            pk=id,
        )
        if service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can edit it."
            )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "only open requests can be edited."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "a request cannot be edited after a bid is accepted."},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = serializers.ServiceRequestSerializer(
            service_request,
            data=_prepare_request_data(request),
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        scalar_changed = bool(serializer.validated_data)
        serializer.save()

        nested_changed = _apply_attachments(request, service_request)

        if scalar_changed or nested_changed:
            service_request.version += 1
            service_request.save(update_fields=["version"])
            # Never rewrite the bids themselves; only flag that the Providers
            # must revalidate their proposals against the new requirements.
            _mark_bids_for_review(service_request)

        close_if_expired(service_request, changed_by=request.user)

    service_request = _request_queryset().get(pk=id)
    return _request_response(service_request, include_private=True, include_bids=True)


def _cancel_request(request, id):
    if ServiceRequest.objects.filter(
        pk=id, kind=ServiceRequest.Kind.VISIT
    ).exists():
        from .visit_views import visit_cancel

        return visit_cancel(request, id)
    with transaction.atomic():
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)).select_related(
                "client", "service"
            ),
            pk=id,
        )
        if service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can cancel it."
            )
        close_if_expired(service_request, changed_by=request.user)

        if service_request.status == ServiceRequest.Status.CANCELLED:
            service_request = _request_queryset().get(pk=id)
            return _request_response(
                service_request, include_private=True, include_bids=True
            )
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "only open requests can be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "a request cannot be cancelled after a bid is accepted."},
                status=status.HTTP_409_CONFLICT,
            )

        previous = service_request.status
        service_request.status = ServiceRequest.Status.CANCELLED
        service_request.save(update_fields=["status"])
        _record_status(
            service_request,
            previous_status=previous,
            new_status=ServiceRequest.Status.CANCELLED,
            user=request.user,
        )
        service_request.bids.filter(
            status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
        ).update(status=Bid.Status.REJECTED, requires_review=False)
        cancel_unfinished_visits(service_request, request.user)

    service_request = _request_queryset().get(pk=id)
    return _request_response(service_request, include_private=True, include_bids=True)


@extend_schema(
    tags=["Service requests"],
    summary="Cancel an open service request",
    description=(
        "Only the owner can cancel. Requests that are expired or already awarded "
        "cannot be cancelled."
    ),
    request=None,
    responses={
        200: serializers.ServiceRequestSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def service_request_cancel(request, id):
    return _cancel_request(request, id)


@extend_schema(
    tags=["Service requests"],
    summary="List a request's status history",
    description="Owner only.",
    responses={
        200: serializers.RequestStatusHistorySerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def service_request_history(request, id):
    service_request = _get_owned_request(request.user, id)
    history = service_request.status_history.select_related("changed_by").all()
    return Response(
        [
            {
                "id": entry.id,
                "previous_status": entry.previous_status,
                "new_status": entry.new_status,
                "changed_by": (
                    serializers.ProviderAdminUserSerializer(entry.changed_by).data
                    if entry.changed_by
                    else None
                ),
                "changed_at": entry.changed_at,
            }
            for entry in history
        ]
    )


@extend_schema(
    methods=["GET"],
    tags=["Bids"],
    summary="List the bids received for a service request",
    description="Owner only. The exact address is never included here.",
    responses={
        200: serializers.BidSerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["POST"],
    tags=["Bids"],
    summary="Submit a bid for a service request",
    description=(
        "Provider Admins only. A provider may hold a single active bid per "
        "request. The bid records the request version it was written against."
    ),
    request=serializers.BidCreateSerializer,
    responses={
        201: serializers.BidSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def service_request_bids(request, id):
    service_request = get_object_or_404(_request_queryset(), pk=id)

    if request.method == "POST":
        return _create_bid_for_request(request, service_request.id)

    if service_request.client_id != request.user.id:
        raise PermissionDenied(
            "only the client who published this request can view its bids."
        )
    close_if_expired(service_request, changed_by=request.user)
    bids = service_request.bids.select_related("provider").all()
    return Response(serializers.BidSerializer(bids, many=True).data)
