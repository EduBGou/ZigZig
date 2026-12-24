"""Provider marketplace views."""

from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from .. import serializers
from ..models import ServiceRequest
from ..services.service_requests import close_if_expired
from .helpers import _is_awarded_provider, _request_queryset, _request_response
from .search_views import SEARCH_PARAMETERS, search_service_requests


@extend_schema(
    tags=["Marketplace"],
    summary="Search and discover open service requests",
    description=(
        "Lists open, non-expired service requests that are still accepting bids. "
        "Accessible to any authenticated user. Exact addresses are never returned. "
        "Filters are orthogonal and combined with AND: `search`/`q`, "
        "`services`/`service`, `cities`/`city`, `states`/`state`, `category`, "
        "`neighborhood`, `min_budget` and `max_budget`. Set `only_matching=true` "
        "(provider-admin context required) to additionally restrict results to "
        "the provider's specialties and service areas. Paginated."
    ),
    parameters=SEARCH_PARAMETERS,
    responses={200: serializers.ServiceRequestSearchSerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def marketplace_requests(request):
    """Unified marketplace browse/search endpoint."""
    return search_service_requests(request)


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
    service_request = get_object_or_404(
        _request_queryset().filter(kind=ServiceRequest.Kind.PUBLIC_SERVICE),
        pk=id,
    )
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
