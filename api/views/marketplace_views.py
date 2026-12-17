"""Provider marketplace views."""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import ServiceRequest
from ..services.service_requests import close_if_expired, expire_overdue_requests
from .helpers import _is_awarded_provider, _request_queryset, _request_response
from .search_views import search_service_requests


MARKETPLACE_PARAMETERS = [
    OpenApiParameter(
        "service",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Service id or exact service name.",
    ),
    OpenApiParameter(
        "category",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Service category slug.",
    ),
    OpenApiParameter("city", OpenApiTypes.STR, OpenApiParameter.QUERY),
    OpenApiParameter("state", OpenApiTypes.STR, OpenApiParameter.QUERY),
    OpenApiParameter(
        "neighborhood",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Case-insensitive partial match.",
    ),
    OpenApiParameter("min_budget", OpenApiTypes.DECIMAL, OpenApiParameter.QUERY),
    OpenApiParameter("max_budget", OpenApiTypes.DECIMAL, OpenApiParameter.QUERY),
    OpenApiParameter(
        "q",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Search in the request title and description.",
    ),
]


@extend_schema(
    tags=["Marketplace"],
    summary="Discover open service requests",
    description=(
        "Lists open requests that have not expired. Only the approximate location "
        "(city, state and neighborhood) is exposed; the exact address is never "
        "returned by this endpoint."
    ),
    parameters=MARKETPLACE_PARAMETERS,
    responses=serializers.ServiceRequestSerializer(many=True),
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def marketplace_requests(request):
    """Open requests a Provider can discover. Always omits the exact address."""
    if any(
        parameter in request.query_params
        for parameter in (
            "search",
            "q",
            "filter",
            "services",
            "cities",
            "states",
            "page",
            "page_size",
        )
    ):
        return search_service_requests(request)

    expire_overdue_requests()
    queryset = _request_queryset().filter(
        status=ServiceRequest.Status.OPEN,
        expires_at__gt=timezone.now(),
    )

    service = request.query_params.get("service")
    if service:
        if str(service).isdigit():
            queryset = queryset.filter(service_id=service)
        else:
            queryset = queryset.filter(service__name__iexact=service)

    category = request.query_params.get("category") or request.query_params.get(
        "service_category"
    )
    if category:
        queryset = queryset.filter(service__category=category)

    city = request.query_params.get("city")
    if city:
        queryset = queryset.filter(city__iexact=city)

    state = request.query_params.get("state")
    if state:
        queryset = queryset.filter(state__iexact=state)

    neighborhood = request.query_params.get("neighborhood")
    if neighborhood:
        queryset = queryset.filter(neighborhood__icontains=neighborhood)

    max_budget = request.query_params.get("max_budget")
    if max_budget:
        queryset = queryset.filter(
            Q(budget_min__isnull=True) | Q(budget_min__lte=max_budget)
        )

    min_budget = request.query_params.get("min_budget")
    if min_budget:
        queryset = queryset.filter(
            Q(budget_max__isnull=True) | Q(budget_max__gte=min_budget)
        )

    search = request.query_params.get("q") or request.query_params.get("search")
    if search:
        queryset = queryset.filter(
            Q(title__icontains=search) | Q(description__icontains=search)
        )

    serializer = serializers.ServiceRequestSerializer(
        queryset,
        many=True,
        context={"include_private": False, "include_bids": False},
    )
    return Response(serializer.data)


@extend_schema(
    tags=["Marketplace"],
    summary="Retrieve a service request from the marketplace",
    description=(
        "Exact address fields (`address_line`, `postal_code`, `latitude`, "
        "`longitude`) are only included for the request owner or the provider "
        "whose bid was accepted."
    ),
    parameters=[
        OpenApiParameter("id", OpenApiTypes.INT, OpenApiParameter.PATH),
    ],
    responses={
        200: serializers.ServiceRequestSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def marketplace_request_detail(request, id):
    service_request = get_object_or_404(_request_queryset(), pk=id)
    close_if_expired(service_request, changed_by=request.user)

    include_private = (
        service_request.client_id == request.user.id
        or _is_awarded_provider(request.user, service_request)
    )
    return _request_response(
        service_request,
        include_private=include_private,
        include_bids=service_request.client_id == request.user.id,
    )
