"""Bid submission, revision, review and acceptance views."""

from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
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
    ProviderAdmin,
    Quote,
    QuoteItem,
    ServiceRequest,
)
from ..services.notifications import notify, notify_provider_admins
from ..services.service_requests import close_if_expired
from .helpers import (
    _is_provider_admin,
    _record_status,
    _request_has_accepted_bid,
)


def _bid_response(bid, status_code=status.HTTP_200_OK):
    return Response(serializers.BidSerializer(bid).data, status=status_code)


def _get_bid_with_relations(bid_id):
    return get_object_or_404(
        Bid.objects.select_related("provider", "service_request"), pk=bid_id
    )


def _bid_visible_to(user, bid):
    return bid.service_request.client_id == user.id or _is_provider_admin(
        user, bid.provider
    )


def _create_bid_for_request(request, service_request_id):
    data = request.data.copy()
    if not data.get("provider") and not data.get("provider_id"):
        admin_roles = ProviderAdmin.objects.filter(user=request.user).select_related(
            "provider"
        )
        count = admin_roles.count()
        if count == 0:
            raise PermissionDenied("only provider admins can submit bids.")
        if count > 1:
            raise DRFValidationError(
                {
                    "provider_id": "provider_id is required when you manage multiple providers."
                }
            )
        data["provider"] = admin_roles.first().provider_id

    serializer = serializers.BidCreateSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    validated = dict(serializer.validated_data)
    provider = validated.pop("provider")
    validated.pop("provider_id", None)
    validated.pop("start_datetime", None)
    validated.pop("end_datetime", None)

    with transaction.atomic():
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(), pk=service_request_id
        )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this service request is no longer open for bids."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "this service request has already been awarded."},
                status=status.HTTP_409_CONFLICT,
            )
        if not _is_provider_admin(request.user, provider):
            raise PermissionDenied("only provider admins can submit bids.")
        if service_request.bids.filter(
            provider=provider,
            status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW],
        ).exists():
            return Response(
                {
                    "detail": "this provider already has an active bid; revise it instead."
                },
                status=status.HTTP_409_CONFLICT,
            )

        highest_version = (
            service_request.bids.filter(provider=provider).aggregate(
                max_version=Max("version")
            )["max_version"]
            or 0
        )
        bid = Bid.objects.create(
            service_request=service_request,
            provider=provider,
            version=highest_version + 1,
            request_version=service_request.version,
            status=Bid.Status.SUBMITTED,
            requires_review=False,
            **validated,
        )
        notify(
            service_request.client,
            Notification.Type.BID_RECEIVED,
            data={
                "service_request_id": service_request.id,
                "bid_id": bid.id,
                "provider_id": provider.id,
            },
            dedup_key=f"bid_received:{bid.id}",
            title="New bid received",
            body=f"{provider.name} submitted a bid for {service_request.title}.",
        )

    return _bid_response(bid, status_code=status.HTTP_201_CREATED)


@extend_schema(
    tags=["Bids"],
    summary="Submit a bid",
    description=(
        "Provider Admins only. Equivalent to `POST /service-requests/{id}/bids` "
        "with the request id in the body."
    ),
    request=serializers.BidCreateSerializer,
    responses={
        201: serializers.BidSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bids(request):
    service_request_id = (
        request.data.get("service_request")
        or request.data.get("service_request_id")
        or request.query_params.get("service_request")
    )
    if not service_request_id:
        return Response(
            {"detail": "service_request is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return _create_bid_for_request(request, service_request_id)


@extend_schema(
    methods=["GET"],
    tags=["Bids"],
    summary="Retrieve a bid",
    description=(
        "Visible to the bidding provider and to the client who owns the request. "
        "The exact address is only included once the bid has been accepted."
    ),
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["PATCH"],
    tags=["Bids"],
    summary="Revise or review a bid",
    description=(
        "Send revision fields to create a new bid version (superseding the old "
        "one). Send no revision fields to confirm the bid still applies to the "
        "current request version."
    ),
    request=serializers.BidRevisionSerializer,
    responses={
        200: serializers.BidSerializer,
        201: serializers.BidSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["DELETE"],
    tags=["Bids"],
    summary="Withdraw a bid",
    description="Alias for `POST /bids/{id}/withdraw`.",
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def bid_detail(request, id):
    bid = _get_bid_with_relations(id)
    if not _bid_visible_to(request.user, bid):
        raise PermissionDenied("you cannot view this bid.")

    if request.method == "GET":
        return _bid_response(bid)

    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can change this bid.")

    if request.method == "DELETE":
        return _withdraw_bid(request, bid)

    revision_fields = {
        "pricing_model",
        "price",
        "visit_fee",
        "deductible_visit_fee",
        "proposed_start",
        "proposed_end",
        "start_datetime",
        "end_datetime",
        "conditions",
        "warranty_days",
        "warranty_terms",
        "message",
        "expires_at",
    }
    if revision_fields.intersection(request.data.keys()):
        return _revise_bid(request, bid)

    return _review_bid(request, bid)


@extend_schema(
    tags=["Bids"],
    summary="Revise a bid",
    description=(
        "Creates a new bid version for the updated requirements and marks the "
        "previous version as superseded. The bidding provider only."
    ),
    request=serializers.BidRevisionSerializer,
    responses={
        201: serializers.BidSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bid_revise(request, id):
    bid = _get_bid_with_relations(id)
    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can revise this bid.")
    return _revise_bid(request, bid)


def _revise_bid(request, bid):
    if bid.status not in [Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]:
        return Response(
            {"detail": "only an active bid can be revised."},
            status=status.HTTP_409_CONFLICT,
        )

    base = {
        "provider": bid.provider_id,
        "pricing_model": bid.pricing_model,
        "price": bid.price,
        "visit_fee": bid.visit_fee,
        "deductible_visit_fee": bid.deductible_visit_fee,
        "proposed_start": bid.proposed_start,
        "proposed_end": bid.proposed_end,
        "conditions": bid.conditions,
        "warranty_days": bid.warranty_days,
        "warranty_terms": bid.warranty_terms,
        "message": bid.message,
        "expires_at": bid.expires_at,
    }
    for key, value in request.data.items():
        if key not in ("provider", "provider_id", "service_request", "version"):
            base[key] = value

    serializer = serializers.BidCreateSerializer(data=base)
    serializer.is_valid(raise_exception=True)
    validated = dict(serializer.validated_data)
    validated.pop("provider", None)
    validated.pop("provider_id", None)
    validated.pop("start_datetime", None)
    validated.pop("end_datetime", None)

    with transaction.atomic():
        locked_bid = get_object_or_404(Bid.objects.select_for_update(), pk=bid.pk)
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(),
            pk=locked_bid.service_request_id,
        )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this service request is no longer open for bids."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "this service request has already been awarded."},
                status=status.HTTP_409_CONFLICT,
            )
        if not _is_provider_admin(request.user, locked_bid.provider):
            raise PermissionDenied("only the bidding provider can revise this bid.")
        if locked_bid.status not in [
            Bid.Status.SUBMITTED,
            Bid.Status.REQUIRES_REVIEW,
        ]:
            return Response(
                {"detail": "only an active bid can be revised."},
                status=status.HTTP_409_CONFLICT,
            )

        highest_version = (
            service_request.bids.filter(provider=locked_bid.provider).aggregate(
                max_version=Max("version")
            )["max_version"]
            or locked_bid.version
        )

        locked_bid.status = Bid.Status.SUPERSEDED
        locked_bid.save(update_fields=["status"])

        new_bid = Bid.objects.create(
            service_request=service_request,
            provider=locked_bid.provider,
            version=highest_version + 1,
            request_version=service_request.version,
            status=Bid.Status.SUBMITTED,
            requires_review=False,
            **validated,
        )
        notify(
            service_request.client,
            Notification.Type.BID_RECEIVED,
            data={
                "service_request_id": service_request.id,
                "bid_id": new_bid.id,
                "provider_id": locked_bid.provider_id,
            },
            dedup_key=f"bid_received:{new_bid.id}",
            title="Revised bid received",
            body=(
                f"{locked_bid.provider.name} revised its bid for "
                f"{service_request.title}."
            ),
        )

    return _bid_response(new_bid, status_code=status.HTTP_201_CREATED)


@extend_schema(
    tags=["Bids"],
    summary="Review a bid against the current request version",
    description=(
        "Confirms the bid still applies after the request was edited, clearing "
        "the review flag and updating `request_version`. The bidding provider only."
    ),
    request=serializers.BidReviewSerializer,
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bid_review(request, id):
    bid = _get_bid_with_relations(id)
    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can review this bid.")
    return _review_bid(request, bid)


def _review_bid(request, bid):
    with transaction.atomic():
        locked_bid = get_object_or_404(Bid.objects.select_for_update(), pk=bid.pk)
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(),
            pk=locked_bid.service_request_id,
        )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this service request is no longer open."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "this service request has already been awarded."},
                status=status.HTTP_409_CONFLICT,
            )
        if not _is_provider_admin(request.user, locked_bid.provider):
            raise PermissionDenied("only the bidding provider can review this bid.")
        if locked_bid.status not in [
            Bid.Status.SUBMITTED,
            Bid.Status.REQUIRES_REVIEW,
        ]:
            return Response(
                {"detail": "only an active bid can be reviewed."},
                status=status.HTTP_409_CONFLICT,
            )

        locked_bid.requires_review = False
        locked_bid.status = Bid.Status.SUBMITTED
        locked_bid.request_version = service_request.version
        locked_bid.reviewed_at = timezone.now()
        locked_bid.save(
            update_fields=[
                "requires_review",
                "status",
                "request_version",
                "reviewed_at",
            ]
        )

    return _bid_response(locked_bid)


@extend_schema(
    tags=["Bids"],
    summary="Withdraw a bid",
    description="The bidding provider only. Withdrawn bids cannot be accepted.",
    request=None,
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bid_withdraw(request, id):
    bid = _get_bid_with_relations(id)
    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can withdraw this bid.")
    return _withdraw_bid(request, bid)


def _withdraw_bid(request, bid):
    with transaction.atomic():
        locked_bid = get_object_or_404(Bid.objects.select_for_update(), pk=bid.pk)
        if not _is_provider_admin(request.user, locked_bid.provider):
            raise PermissionDenied("only the bidding provider can withdraw this bid.")
        if locked_bid.status not in [
            Bid.Status.SUBMITTED,
            Bid.Status.REQUIRES_REVIEW,
        ]:
            return Response(
                {"detail": "only an active bid can be withdrawn."},
                status=status.HTTP_409_CONFLICT,
            )
        locked_bid.status = Bid.Status.WITHDRAWN
        locked_bid.requires_review = False
        locked_bid.save(update_fields=["status", "requires_review"])

    return _bid_response(locked_bid)


@extend_schema(
    tags=["Bids"],
    summary="Accept a bid and award the request",
    description=(
        "Owner only. Accepting is atomic: the bid is accepted, all other active "
        "bids are rejected, the request is awarded, a booking is created, and the "
        "exact address is unlocked for the awarded provider. Bids written against "
        "an older request version must be reviewed first."
    ),
    request=None,
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bid_accept(request, id):
    with transaction.atomic():
        bid = get_object_or_404(
            Bid.objects.select_for_update().select_related(
                "provider", "service_request"
            ),
            pk=id,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(), pk=bid.service_request_id
        )
        if service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can accept bids."
            )
        close_if_expired(service_request, changed_by=request.user)

        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this service request is not open for acceptance."},
                status=status.HTTP_409_CONFLICT,
            )
        if bid.status not in [Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]:
            return Response(
                {"detail": "this bid is not active."},
                status=status.HTTP_409_CONFLICT,
            )
        if (
            bid.requires_review
            or bid.status == Bid.Status.REQUIRES_REVIEW
            or bid.request_version != service_request.version
        ):
            return Response(
                {
                    "detail": (
                        "the request changed after this bid was submitted; "
                        "the provider must review it before it can be accepted."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if service_request.bids.filter(status=Bid.Status.ACCEPTED).exists():
            return Response(
                {"detail": "another bid has already been accepted."},
                status=status.HTTP_409_CONFLICT,
            )

        bid.status = Bid.Status.ACCEPTED
        bid.requires_review = False
        bid.reviewed_at = timezone.now()
        bid.save(update_fields=["status", "requires_review", "reviewed_at"])

        rejected_bids = list(
            service_request.bids.filter(
                status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
            )
            .exclude(pk=bid.pk)
            .values_list("id", "provider_id")
        )
        service_request.bids.filter(
            status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
        ).exclude(pk=bid.pk).update(status=Bid.Status.REJECTED)

        previous = service_request.status
        service_request.status = ServiceRequest.Status.AWARDED
        service_request.save(update_fields=["status"])
        _record_status(
            service_request,
            previous_status=previous,
            new_status=ServiceRequest.Status.AWARDED,
            user=request.user,
        )

        # Acceptance is the only path that creates a booking and unlocks the
        # exact address for the awarded Provider. Budget bids create a visit
        # booking; their execution booking is created when a quote is accepted.
        booking_kind = (
            Booking.Kind.VISIT
            if bid.pricing_model == Bid.PricingModel.BUDGET
            else Booking.Kind.EXECUTION
        )
        Booking.objects.get_or_create(
            bid=bid,
            kind=booking_kind,
            defaults={
                "service_request": service_request,
                "start_datetime": bid.proposed_start,
                "end_datetime": bid.proposed_end,
                "warranty_days": bid.warranty_days,
                "warranty_terms": bid.warranty_terms,
            },
        )
        notify_provider_admins(
            bid.provider,
            Notification.Type.BID_ACCEPTED,
            data={
                "service_request_id": service_request.id,
                "bid_id": bid.id,
                "provider_id": bid.provider_id,
            },
            dedup_key=f"bid_accepted:{bid.id}",
            title="Bid accepted",
            body=f"Your bid for {service_request.title} was accepted.",
        )
        for rejected_bid_id, rejected_provider_id in rejected_bids:
            notify_provider_admins(
                rejected_provider_id,
                Notification.Type.BID_REJECTED,
                data={
                    "service_request_id": service_request.id,
                    "bid_id": rejected_bid_id,
                    "provider_id": rejected_provider_id,
                },
                dedup_key=f"bid_rejected:{rejected_bid_id}",
                title="Bid rejected",
                body=(
                    f"Your bid for {service_request.title} was not selected."
                ),
            )

    return _bid_response(bid)


@extend_schema(
    tags=["Bids"],
    summary="Reject a bid",
    description="Owner only. The request stays open for other bids.",
    request=None,
    responses={
        200: serializers.BidSerializer,
        403: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bid_reject(request, id):
    with transaction.atomic():
        bid = get_object_or_404(
            Bid.objects.select_for_update().select_related(
                "provider", "service_request"
            ),
            pk=id,
        )
        if bid.service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can reject bids."
            )
        if bid.status not in [Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]:
            return Response(
                {"detail": "only an active bid can be rejected."},
                status=status.HTTP_409_CONFLICT,
            )
        bid.status = Bid.Status.REJECTED
        bid.requires_review = False
        bid.save(update_fields=["status", "requires_review"])
        notify_provider_admins(
            bid.provider_id,
            Notification.Type.BID_REJECTED,
            data={
                "service_request_id": bid.service_request_id,
                "bid_id": bid.id,
                "provider_id": bid.provider_id,
            },
            dedup_key=f"bid_rejected:{bid.id}",
            title="Bid rejected",
            body=(
                f"Your bid for {bid.service_request.title} was not selected."
            ),
        )

    return _bid_response(bid)


@extend_schema(
    methods=["GET"],
    tags=["Bids"],
    summary="List quotes for a bid",
    responses={
        200: serializers.QuoteSerializer(many=True),
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["POST"],
    tags=["Bids"],
    summary="Submit a quote for a bid",
    description=(
        "Provider Admin of the bidding provider only. Accepts optional "
        "`warranty_days` and `warranty_terms` in addition to price and scope."
    ),
    request=serializers.QuoteCreateSerializer,
    responses={
        201: serializers.QuoteSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def bid_quotes(request, id):
    bid = _get_bid_with_relations(id)
    if request.method == "GET":
        if not _bid_visible_to(request.user, bid):
            raise PermissionDenied("you cannot view quotes for this bid.")
        quotes = bid.quotes.select_related("bid").prefetch_related("items").all()
        return Response(serializers.QuoteSerializer(quotes, many=True).data)

    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can submit quotes.")

    serializer = serializers.QuoteCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    validated = dict(serializer.validated_data)
    items = validated.pop("items", [])

    with transaction.atomic():
        locked_bid = get_object_or_404(
            Bid.objects.select_for_update().select_related("provider"),
            pk=bid.pk,
        )
        if not _is_provider_admin(request.user, locked_bid.provider):
            raise PermissionDenied("only the bidding provider can submit quotes.")
        if locked_bid.status in [
            Bid.Status.WITHDRAWN,
            Bid.Status.REJECTED,
            Bid.Status.SUPERSEDED,
            Bid.Status.EXPIRED,
        ]:
            return Response(
                {"detail": "quotes cannot be submitted for this bid."},
                status=status.HTTP_409_CONFLICT,
            )
        highest_version = (
            locked_bid.quotes.aggregate(max_version=Max("version"))["max_version"]
            or 0
        )
        quote = Quote.objects.create(
            bid=locked_bid,
            version=highest_version + 1,
            status=Quote.Status.SENT,
            **validated,
        )
        for item in items:
            QuoteItem.objects.create(quote=quote, **item)

    quote = Quote.objects.select_related("bid").prefetch_related("items").get(pk=quote.pk)
    return Response(
        serializers.QuoteSerializer(quote).data,
        status=status.HTTP_201_CREATED,
    )


@extend_schema(
    tags=["Bids"],
    summary="Accept a quote and create the execution booking",
    description=(
        "Client who owns the request only. Copies the quote's warranty data to "
        "the execution Booking, atomically."
    ),
    request=None,
    responses={
        200: serializers.QuoteSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def quote_accept(request, id):
    with transaction.atomic():
        quote = get_object_or_404(
            Quote.objects.select_for_update().select_related(
                "bid__provider", "bid__service_request"
            ),
            pk=id,
        )
        bid = get_object_or_404(
            Bid.objects.select_for_update().select_related(
                "provider", "service_request"
            ),
            pk=quote.bid_id,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(),
            pk=bid.service_request_id,
        )
        if service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can accept quotes."
            )
        if quote.status not in [Quote.Status.DRAFT, Quote.Status.SENT]:
            return Response(
                {"detail": "this quote is not active."},
                status=status.HTTP_409_CONFLICT,
            )
        if service_request.bids.filter(status=Bid.Status.ACCEPTED).exclude(
            pk=bid.pk
        ).exists():
            return Response(
                {"detail": "another bid has already been accepted."},
                status=status.HTTP_409_CONFLICT,
            )
        if bid.status in [
            Bid.Status.WITHDRAWN,
            Bid.Status.REJECTED,
            Bid.Status.EXPIRED,
            Bid.Status.SUPERSEDED,
        ]:
            return Response(
                {"detail": "this bid is not active."},
                status=status.HTTP_409_CONFLICT,
            )

        if bid.status != Bid.Status.ACCEPTED:
            bid.status = Bid.Status.ACCEPTED
            bid.requires_review = False
            bid.reviewed_at = timezone.now()
            bid.save(update_fields=["status", "requires_review", "reviewed_at"])
            rejected_bids = list(
                service_request.bids.filter(
                    status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
                )
                .exclude(pk=bid.pk)
                .values_list("id", "provider_id")
            )
            service_request.bids.filter(
                status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
            ).exclude(pk=bid.pk).update(status=Bid.Status.REJECTED)
            notify_provider_admins(
                bid.provider,
                Notification.Type.BID_ACCEPTED,
                data={
                    "service_request_id": service_request.id,
                    "bid_id": bid.id,
                    "provider_id": bid.provider_id,
                },
                dedup_key=f"bid_accepted:{bid.id}",
                title="Bid accepted",
                body=f"Your bid for {service_request.title} was accepted.",
            )
            for rejected_bid_id, rejected_provider_id in rejected_bids:
                notify_provider_admins(
                    rejected_provider_id,
                    Notification.Type.BID_REJECTED,
                    data={
                        "service_request_id": service_request.id,
                        "bid_id": rejected_bid_id,
                        "provider_id": rejected_provider_id,
                    },
                    dedup_key=f"bid_rejected:{rejected_bid_id}",
                    title="Bid rejected",
                    body=(
                        f"Your bid for {service_request.title} was not selected."
                    ),
                )
        if service_request.status == ServiceRequest.Status.OPEN:
            previous = service_request.status
            service_request.status = ServiceRequest.Status.AWARDED
            service_request.save(update_fields=["status"])
            _record_status(
                service_request,
                previous_status=previous,
                new_status=ServiceRequest.Status.AWARDED,
                user=request.user,
            )
        elif service_request.status != ServiceRequest.Status.AWARDED:
            return Response(
                {"detail": "this service request is not open for acceptance."},
                status=status.HTTP_409_CONFLICT,
            )

        quote.status = Quote.Status.ACCEPTED
        quote.save(update_fields=["status"])
        Quote.objects.filter(bid=bid).exclude(pk=quote.pk).filter(
            status__in=[Quote.Status.DRAFT, Quote.Status.SENT]
        ).update(status=Quote.Status.REJECTED)

        Booking.objects.get_or_create(
            bid=bid,
            kind=Booking.Kind.EXECUTION,
            defaults={
                "service_request": service_request,
                "quote": quote,
                "start_datetime": bid.proposed_start,
                "end_datetime": bid.proposed_end,
                "warranty_days": quote.warranty_days,
                "warranty_terms": quote.warranty_terms,
            },
        )

    quote = Quote.objects.select_related("bid").prefetch_related("items").get(pk=quote.pk)
    return Response(serializers.QuoteSerializer(quote).data)


@extend_schema(
    tags=["Bids"],
    summary="Reject a quote",
    description="Client who owns the request only.",
    request=None,
    responses={
        200: serializers.QuoteSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def quote_reject(request, id):
    with transaction.atomic():
        quote = get_object_or_404(
            Quote.objects.select_for_update().select_related(
                "bid__service_request"
            ),
            pk=id,
        )
        if quote.bid.service_request.client_id != request.user.id:
            raise PermissionDenied(
                "only the client who published this request can reject quotes."
            )
        if quote.status not in [Quote.Status.DRAFT, Quote.Status.SENT]:
            return Response(
                {"detail": "only an active quote can be rejected."},
                status=status.HTTP_409_CONFLICT,
            )
        quote.status = Quote.Status.REJECTED
        quote.save(update_fields=["status"])

    quote = Quote.objects.select_related("bid").prefetch_related("items").get(pk=quote.pk)
    return Response(serializers.QuoteSerializer(quote).data)
