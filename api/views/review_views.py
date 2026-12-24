"""Client review creation, editing, deletion, history and provider listings."""

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import (
    Bid,
    Booking,
    Provider,
    Review,
    ReviewHistory,
    ServiceRequest,
)


class ReviewPagination(PageNumberPagination):
    """Page-number pagination for provider reviews."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _positive_int(value, name, default):
    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError({name: "must be an integer."})
    if number < 1:
        raise ValidationError({name: "must be a positive integer."})
    return number


def _review_queryset():
    return Review.objects.select_related("client", "provider", "service_request")


def _record_review_history(
    review,
    action,
    changed_by,
    previous_rating=None,
    previous_comment="",
):
    ReviewHistory.objects.create(
        review=review,
        service_request_id=review.service_request_id,
        provider_id=review.provider_id,
        client_id=review.client_id,
        action=action,
        rating=review.rating,
        comment=review.comment,
        previous_rating=previous_rating,
        previous_comment=previous_comment or "",
        changed_by=changed_by,
    )


def _is_fulfilled(service_request):
    if service_request.bookings.filter(
        status__in=[Booking.Status.COMPLETED, Booking.Status.REFUNDED]
    ).exists():
        return True
    if service_request.status == ServiceRequest.Status.COMPLETED:
        return True
    return False


def _resolve_provider(service_request, data):
    """Find the provider attached to the fulfilled request/booking."""

    bookings = list(
        service_request.bookings.select_related("bid__provider").order_by("id")
    )
    completed = [
        booking
        for booking in bookings
        if booking.status in (Booking.Status.COMPLETED, Booking.Status.REFUNDED)
    ]
    for booking in completed + bookings:
        if booking.bid_id and booking.bid.provider_id:
            return booking.bid.provider

    accepted = (
        service_request.bids.select_related("provider")
        .filter(status=Bid.Status.ACCEPTED)
        .first()
    )
    if accepted is not None:
        return accepted.provider

    raw = data.get("provider_id") or data.get("provider")
    if isinstance(raw, dict):
        raw = raw.get("id") or raw.get("provider_id")
    if raw not in (None, ""):
        try:
            return Provider.objects.get(pk=int(raw))
        except (Provider.DoesNotExist, TypeError, ValueError):
            raise ValidationError({"provider": "provider not found."})

    bid = (
        service_request.bids.select_related("provider").order_by("id").first()
    )
    if bid is not None:
        return bid.provider
    return None


def _validate_review(data, partial=True):
    serializer = serializers.ReviewWriteSerializer(data=data, partial=partial)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _edit_review(review, validated_data):
    previous_rating = review.rating
    previous_comment = review.comment
    if "rating" in validated_data:
        review.rating = validated_data["rating"]
    if "comment" in validated_data:
        review.comment = validated_data["comment"]
    review.is_edited = True
    review.updated_at = timezone.now()
    review.save(update_fields=["rating", "comment", "is_edited", "updated_at"])
    _record_review_history(
        review,
        ReviewHistory.Action.UPDATED,
        review.client,
        previous_rating=previous_rating,
        previous_comment=previous_comment,
    )
    return review


def _delete_review(review):
    _record_review_history(
        review,
        ReviewHistory.Action.DELETED,
        review.client,
    )
    review.delete()


@extend_schema(
    methods=["GET"],
    tags=["Service requests"],
    summary="Retrieve the review for a service request",
    responses={
        200: serializers.ReviewSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["POST"],
    tags=["Service requests"],
    summary="Create a review for a fulfilled service request",
    description=(
        "Only the request's Client can review the Provider after the request or "
        "booking is completed. Each service request can be reviewed once."
    ),
    request=serializers.ReviewWriteSerializer,
    responses={
        201: serializers.ReviewSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["PATCH", "PUT"],
    tags=["Service requests"],
    summary="Edit the review for a service request",
    request=serializers.ReviewWriteSerializer,
    responses={
        200: serializers.ReviewSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["DELETE"],
    tags=["Service requests"],
    summary="Delete the review for a service request",
    responses={
        204: None,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST", "PATCH", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def service_request_review(request, id):
    if request.method == "POST":
        with transaction.atomic():
            service_request = get_object_or_404(
                ServiceRequest.objects.select_for_update().select_related("client"),
                pk=id,
            )
            if service_request.client_id != request.user.id:
                raise PermissionDenied(
                    "only the client of this service request can review it."
                )
            if Review.objects.filter(service_request_id=service_request.id).exists():
                return Response(
                    {"detail": "this service request has already been reviewed."},
                    status=status.HTTP_409_CONFLICT,
                )
            if not _is_fulfilled(service_request):
                return Response(
                    {"detail": "only fulfilled service requests can be reviewed."},
                    status=status.HTTP_409_CONFLICT,
                )

            validated = _validate_review(request.data, partial=False)
            provider = _resolve_provider(service_request, request.data)
            if provider is None:
                return Response(
                    {"detail": "no provider is associated with this service request."},
                    status=status.HTTP_409_CONFLICT,
                )
            try:
                review = Review.objects.create(
                    client=request.user,
                    service_request=service_request,
                    provider=provider,
                    rating=validated["rating"],
                    comment=validated.get("comment", ""),
                )
            except IntegrityError:
                return Response(
                    {"detail": "this service request has already been reviewed."},
                    status=status.HTTP_409_CONFLICT,
                )
            _record_review_history(
                review, ReviewHistory.Action.CREATED, request.user
            )
        return Response(
            serializers.ReviewSerializer(review).data,
            status=status.HTTP_201_CREATED,
        )

    if request.method == "GET":
        service_request = get_object_or_404(
            ServiceRequest.objects.select_related("client"), pk=id
        )
        is_owner = service_request.client_id == request.user.id
        if not is_owner:
            is_awarded_provider = service_request.bids.filter(
                status=Bid.Status.ACCEPTED, provider__admins__user=request.user
            ).exists()
            if not is_awarded_provider:
                raise PermissionDenied(
                    "only the client or the awarded provider can view this review."
                )
        review = (
            _review_queryset().filter(service_request_id=service_request.id).first()
        )
        if review is None:
            return Response(
                {"detail": "review not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(serializers.ReviewSerializer(review).data)

    with transaction.atomic():
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update().select_related("client"),
            pk=id,
        )
        if service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client of this service request can modify its review."
            )
        review = (
            _review_queryset()
            .select_for_update()
            .filter(service_request_id=service_request.id)
            .first()
        )
        if review is None:
            return Response(
                {"detail": "review not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if request.method == "DELETE":
            _delete_review(review)
            return Response(status=status.HTTP_204_NO_CONTENT)
        validated = _validate_review(request.data)
        _edit_review(review, validated)
    return Response(serializers.ReviewSerializer(review).data)


@extend_schema(
    methods=["GET"],
    tags=["Service requests"],
    summary="Retrieve a review",
    responses={200: serializers.ReviewSerializer, 404: serializers.DetailSerializer},
)
@extend_schema(
    methods=["PATCH", "PUT"],
    tags=["Service requests"],
    summary="Edit a review",
    description="Only the Client who wrote the review can edit it.",
    request=serializers.ReviewWriteSerializer,
    responses={
        200: serializers.ReviewSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["DELETE"],
    tags=["Service requests"],
    summary="Delete a review",
    description="Only the Client who wrote the review can delete it.",
    responses={
        204: None,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET", "PATCH", "PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def review_detail(request, id):
    if request.method == "GET":
        review = get_object_or_404(_review_queryset(), pk=id)
        return Response(serializers.ReviewSerializer(review).data)

    with transaction.atomic():
        review = get_object_or_404(
            _review_queryset().select_for_update(), pk=id
        )
        if review.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who wrote this review can modify it."
            )
        if request.method == "DELETE":
            _delete_review(review)
            return Response(status=status.HTTP_204_NO_CONTENT)
        validated = _validate_review(request.data)
        _edit_review(review, validated)
    return Response(serializers.ReviewSerializer(review).data)


@extend_schema(
    tags=["Service requests"],
    summary="List a review's history",
    responses={200: serializers.ReviewHistorySerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def review_history(request, id):
    review = get_object_or_404(Review, pk=id)
    entries = review.history.select_related("changed_by", "client").all()
    return Response(serializers.ReviewHistorySerializer(entries, many=True).data)


@extend_schema(
    tags=["Service requests"],
    summary="List the history of a service request's review",
    responses={200: serializers.ReviewHistorySerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def service_request_review_history(request, id):
    service_request = get_object_or_404(ServiceRequest, pk=id)
    if service_request.client_id != request.user.id:
        is_awarded_provider = service_request.bids.filter(
            status=Bid.Status.ACCEPTED, provider__admins__user=request.user
        ).exists()
        if not is_awarded_provider:
            raise PermissionDenied(
                "only the client or the awarded provider can view this history."
            )
    entries = ReviewHistory.objects.filter(service_request_id=id).select_related(
        "changed_by", "client"
    )
    return Response(serializers.ReviewHistorySerializer(entries, many=True).data)


@extend_schema(
    tags=["Providers"],
    summary="List a provider's reviews",
    description="Public, newest first, paginated with `page` and `page_size`.",
    auth=[],
    parameters=[
        OpenApiParameter("page", OpenApiTypes.INT, OpenApiParameter.QUERY),
        OpenApiParameter("page_size", OpenApiTypes.INT, OpenApiParameter.QUERY),
    ],
    responses={
        200: serializers.ReviewSerializer(many=True),
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([AllowAny])
def provider_reviews(request, id):
    provider = get_object_or_404(Provider, pk=id)
    queryset = (
        _review_queryset()
        .filter(provider=provider)
        .order_by("-created_at", "-id")
    )
    page_size = _positive_int(
        request.query_params.get("page_size") or request.query_params.get("limit"),
        "page_size",
        20,
    )
    paginator = ReviewPagination()
    paginator.page_size = min(page_size, 100)
    try:
        page_items = paginator.paginate_queryset(queryset, request)
    except NotFound:
        raise ValidationError({"page": "invalid page number."})
    serializer = serializers.ReviewSerializer(page_items, many=True)
    return paginator.get_paginated_response(serializer.data)
