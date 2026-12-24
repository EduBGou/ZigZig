"""Bid submission, two-sided negotiation, review, withdrawal and acceptance views."""

from decimal import Decimal, InvalidOperation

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
    Notification,
    Provider,
    ProviderAdmin,
    RequestStatusHistory,
    ServiceRequest,
    Visit,
)
from ..services.bookings import (
    cancel_unfinished_visits,
    create_booking_for_bid,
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
        Bid.objects.select_related(
            "provider",
            "author",
            "service_request",
            "service_request__client",
        ).prefetch_related("bookings"),
        pk=bid_id,
    )


def _bid_visible_to(user, bid):
    return bid.service_request.client_id == user.id or _is_provider_admin(
        user, bid.provider
    )


def _side_for_user(user, bid):
    if bid.service_request.client_id == user.id:
        return Bid.Side.CLIENT
    if _is_provider_admin(user, bid.provider):
        return Bid.Side.PROVIDER
    raise PermissionDenied("you cannot participate in this bid negotiation.")


def resolve_provider_for_user(request, data):
    """Resolve which Provider a Provider Admin is acting for."""

    provider = data.get("provider")
    provider_id = data.get("provider_id")
    if isinstance(provider, Provider):
        resolved = provider
    elif provider:
        try:
            resolved = Provider.objects.get(pk=int(provider))
        except (Provider.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError({"provider": "provider not found."})
    elif provider_id not in (None, ""):
        try:
            resolved = Provider.objects.get(pk=int(provider_id))
        except (Provider.DoesNotExist, TypeError, ValueError):
            raise DRFValidationError({"provider_id": "provider not found."})
    else:
        admin_roles = ProviderAdmin.objects.filter(user=request.user).select_related(
            "provider"
        )
        count = admin_roles.count()
        if count == 0:
            raise PermissionDenied("only provider admins can act for a provider.")
        if count > 1:
            raise DRFValidationError(
                {
                    "provider_id": "provider_id is required when you manage multiple providers."
                }
            )
        resolved = admin_roles.first().provider
    if not _is_provider_admin(request.user, resolved):
        raise PermissionDenied("only provider admins can act for this provider.")
    return resolved


def _pending_visit_exists(public_service, provider):
    return Visit.objects.filter(
        origin_request=public_service,
        provider=provider,
        status__in=[ServiceRequest.Status.OPEN, ServiceRequest.Status.AWARDED],
    ).exists()


def _active_service_bid_exists(public_service, provider):
    return Bid.objects.filter(
        service_request=public_service,
        provider=provider,
        status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW],
    ).exists()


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
            ServiceRequest.objects.select_for_update(of=("self",)), pk=service_request_id
        )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.kind != ServiceRequest.Kind.PUBLIC_SERVICE:
            return Response(
                {"detail": "service bids can only be submitted for a PublicService."},
                status=status.HTTP_409_CONFLICT,
            )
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
        if _pending_visit_exists(service_request, provider):
            return Response(
                {
                    "detail": (
                        "this provider already has a pending Visit for this request "
                        "and cannot submit a service bid."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if _active_service_bid_exists(service_request, provider):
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
            author=request.user,
            side=Bid.Side.PROVIDER,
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
        "The exact address is only included while the accepted bid's booking is active."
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
    summary="Revise or counterpropose a bid",
    description=(
        "Send revision/counterproposal fields to create a new immutable Bid version "
        "and supersede the previous one. Either side may counterpropose according to "
        "the turn rules. Send no revision fields to review a bid after a request edit."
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

    if request.method == "DELETE":
        if not _is_provider_admin(request.user, bid.provider):
            raise PermissionDenied("only the bidding provider can withdraw this bid.")
        return _withdraw_bid(request, bid)

    revision_fields = {
        "price",
        "conditions",
        "warranty_days",
        "warranty_terms",
        "estimated_duration",
        "message",
        "expires_at",
    }
    if revision_fields.intersection(request.data.keys()):
        return _revise_bid(request, bid)

    if not _is_provider_admin(request.user, bid.provider):
        raise PermissionDenied("only the bidding provider can review this bid.")
    return _review_bid(request, bid)


@extend_schema(
    tags=["Bids"],
    summary="Counterpropose or revise a bid",
    description=(
        "Creates a new immutable Bid version and marks the previous version "
        "superseded. The opposite side may counterpropose during negotiation."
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
    return _revise_bid(request, bid)


@extend_schema(
    tags=["Bids"],
    summary="Counterpropose or revise a bid",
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
def bid_counter(request, id):
    bid = _get_bid_with_relations(id)
    return _revise_bid(request, bid)


def _revise_bid(request, bid):
    actor_side = _side_for_user(request.user, bid)

    with transaction.atomic():
        locked_bid = get_object_or_404(
            Bid.objects.select_for_update(of=("self",))
            .select_related("provider", "service_request", "author")
            .prefetch_related("bookings"),
            pk=bid.pk,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)),
            pk=locked_bid.service_request_id,
        )
        close_if_expired(service_request, changed_by=request.user)
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this request is no longer open for negotiation."},
                status=status.HTTP_409_CONFLICT,
            )
        if _request_has_accepted_bid(service_request):
            return Response(
                {"detail": "this request has already been awarded."},
                status=status.HTTP_409_CONFLICT,
            )
        if locked_bid.status not in [Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]:
            return Response(
                {"detail": "only an active bid can be counterproposed."},
                status=status.HTTP_409_CONFLICT,
            )

        # The author of the latest version cannot respond to their own proposal.
        # A Provider may still revise its own initial offer before the Client has
        # counterproposed (needed to update an offer after request changes).
        if actor_side == locked_bid.side:
            # Providers may re-offer after a Client request edit (which flags the
            # active bid for review), otherwise only the opposite party may
            # counterpropose to the latest version.
            needs_review_revision = (
                actor_side == Bid.Side.PROVIDER
                and (
                    locked_bid.requires_review
                    or locked_bid.status == Bid.Status.REQUIRES_REVIEW
                )
            )
            if not needs_review_revision:
                return Response(
                    {
                        "detail": (
                            "only the opposite party may respond to the latest bid version."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )

        base = {
            "provider": locked_bid.provider_id,
            "price": locked_bid.price,
            "conditions": locked_bid.conditions,
            "warranty_days": locked_bid.warranty_days,
            "warranty_terms": locked_bid.warranty_terms,
            "estimated_duration": locked_bid.estimated_duration,
            "message": locked_bid.message,
            "expires_at": locked_bid.expires_at,
        }
        for key, value in request.data.items():
            if key not in (
                "provider",
                "provider_id",
                "service_request",
                "version",
                "side",
                "author",
            ):
                base[key] = value

        serializer = serializers.BidCreateSerializer(data=base)
        serializer.is_valid(raise_exception=True)
        validated = dict(serializer.validated_data)
        validated.pop("provider", None)
        validated.pop("provider_id", None)
        validated.pop("start_datetime", None)
        validated.pop("end_datetime", None)

        highest_version = (
            Bid.objects.filter(
                service_request=service_request,
                provider=locked_bid.provider,
            ).aggregate(max_version=Max("version"))["max_version"]
            or locked_bid.version
        )

        locked_bid.status = Bid.Status.SUPERSEDED
        locked_bid.requires_review = False
        locked_bid.save(update_fields=["status", "requires_review"])

        new_bid = Bid.objects.create(
            service_request=service_request,
            provider=locked_bid.provider,
            author=request.user,
            side=actor_side,
            version=highest_version + 1,
            request_version=service_request.version,
            status=Bid.Status.SUBMITTED,
            requires_review=False,
            **validated,
        )
        if actor_side == Bid.Side.PROVIDER:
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
        else:
            notify_provider_admins(
                locked_bid.provider_id,
                Notification.Type.BID_COUNTERED,
                data={
                    "service_request_id": service_request.id,
                    "bid_id": new_bid.id,
                    "provider_id": locked_bid.provider_id,
                },
                dedup_key=f"bid_countered:{new_bid.id}",
                title="Client counterproposed a bid",
                body=(
                    f"The client counterproposed terms for {service_request.title}."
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
        locked_bid = get_object_or_404(
            Bid.objects.select_for_update(of=("self",)).select_related("provider"),
            pk=bid.pk,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)),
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
        locked_bid = get_object_or_404(
            Bid.objects.select_for_update(of=("self",)).select_related("service_request", "provider"),
            pk=bid.pk,
        )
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
        if locked_bid.service_request.kind == ServiceRequest.Kind.VISIT:
            visit = Visit.objects.select_for_update(of=("self",)).get(pk=locked_bid.service_request_id)
            if visit.status == ServiceRequest.Status.OPEN:
                visit.status = ServiceRequest.Status.CANCELLED
                visit.save(update_fields=["status"])
                RequestStatusHistory.objects.create(
                    service_request=visit,
                    previous_status=ServiceRequest.Status.OPEN,
                    new_status=ServiceRequest.Status.CANCELLED,
                    changed_by=request.user,
                )

    return _bid_response(locked_bid)


@extend_schema(
    tags=["Bids"],
    summary="Accept a bid and award the request or Visit",
    description=(
        "Only the opposite party of the latest bid version may accept. Accepting "
        "is atomic: the bid is accepted, the request/Visit is awarded, a booking "
        "and pending payment are created, and the exact address is unlocked for "
        "the awarded Provider. Accepting a service bid rejects competing service "
        "bids and cancels other Providers' unfinished Visits; accepting a Visit "
        "does not change the PublicService or reject other bids."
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
            Bid.objects.select_for_update(of=("self",))
            .select_related("provider", "service_request", "author")
            .prefetch_related("bookings"),
            pk=id,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)),
            pk=bid.service_request_id,
        )
        bid.service_request = service_request
        actor_side = _side_for_user(request.user, bid)
        close_if_expired(service_request, changed_by=request.user)

        if actor_side == bid.side:
            return Response(
                {
                    "detail": (
                        "only the opposite party may respond to the latest bid version."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if service_request.status != ServiceRequest.Status.OPEN:
            return Response(
                {"detail": "this request is not open for acceptance."},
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
        # exact address for the awarded Provider.
        create_booking_for_bid(bid, service_request)

        if service_request.kind == ServiceRequest.Kind.PUBLIC_SERVICE:
            cancel_unfinished_visits(service_request, request.user)

        if actor_side == Bid.Side.CLIENT:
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
        else:
            notify(
                service_request.client,
                Notification.Type.BID_ACCEPTED,
                data={
                    "service_request_id": service_request.id,
                    "bid_id": bid.id,
                    "provider_id": bid.provider_id,
                },
                dedup_key=f"bid_accepted:{bid.id}",
                title="Bid accepted",
                body=f"You accepted the provider's bid for {service_request.title}.",
            )
        if service_request.kind == ServiceRequest.Kind.VISIT:
            notify_provider_admins(
                bid.provider,
                Notification.Type.VISIT_ACCEPTED,
                data={
                    "service_request_id": service_request.id,
                    "visit_id": service_request.id,
                    "origin_request_id": service_request.origin_request_id,
                    "bid_id": bid.id,
                    "provider_id": bid.provider_id,
                },
                dedup_key=f"visit_accepted:{service_request.id}:{bid.id}",
                title="Visit accepted",
                body=f"Visit {service_request.id} was accepted.",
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
    description=(
        "Only the opposite party of the latest bid version may reject. A "
        "PublicService stays open for other bids; rejecting a Visit bid cancels "
        "that Visit."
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
def bid_reject(request, id):
    with transaction.atomic():
        bid = get_object_or_404(
            Bid.objects.select_for_update(of=("self",)).select_related(
                "provider", "service_request", "author"
            ),
            pk=id,
        )
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(of=("self",)),
            pk=bid.service_request_id,
        )
        bid.service_request = service_request
        actor_side = _side_for_user(request.user, bid)
        if actor_side == bid.side:
            return Response(
                {
                    "detail": (
                        "only the opposite party may respond to the latest bid version."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if bid.status not in [Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]:
            return Response(
                {"detail": "only an active bid can be rejected."},
                status=status.HTTP_409_CONFLICT,
            )
        bid.status = Bid.Status.REJECTED
        bid.requires_review = False
        bid.save(update_fields=["status", "requires_review"])
        if service_request.kind == ServiceRequest.Kind.VISIT:
            if service_request.status == ServiceRequest.Status.OPEN:
                service_request.status = ServiceRequest.Status.CANCELLED
                service_request.save(update_fields=["status"])
                RequestStatusHistory.objects.create(
                    service_request=service_request,
                    previous_status=ServiceRequest.Status.OPEN,
                    new_status=ServiceRequest.Status.CANCELLED,
                    changed_by=request.user,
                )

        if actor_side == Bid.Side.CLIENT:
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
        else:
            notify(
                service_request.client,
                Notification.Type.BID_REJECTED,
                data={
                    "service_request_id": bid.service_request_id,
                    "bid_id": bid.id,
                    "provider_id": bid.provider_id,
                },
                dedup_key=f"bid_rejected:{bid.id}",
                title="Bid rejected",
                body=f"The provider rejected your counterproposal.",
            )

    return _bid_response(bid)
