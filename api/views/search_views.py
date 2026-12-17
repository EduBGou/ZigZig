"""Provider-facing service request search views."""

import json

from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models import Bid, ProviderAdmin, Service, ServiceRequest
from ..serializers import ServiceRequestSearchSerializer
from ..services.service_requests import expire_overdue_requests


FILTER_NONE = "none"
FILTER_PROFILE = "profile"
FILTER_CUSTOM = "custom"
FILTER_MODES = (FILTER_NONE, FILTER_PROFILE, FILTER_CUSTOM)


SEARCH_PARAMETERS = [
    OpenApiParameter(
        "search",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description=(
            "Free-text query matched against the service title, request title, "
            "request description, city and state."
        ),
    ),
    OpenApiParameter(
        "filter",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        enum=list(FILTER_MODES),
        description=(
            "Search mode: `none` (all eligible requests), `profile` (provider "
            "specialties and service areas) or `custom` (explicit filters)."
        ),
    ),
    OpenApiParameter(
        "services",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "Service ids for custom filtering. Repeat the parameter or use a "
            "comma-separated list."
        ),
    ),
    OpenApiParameter(
        "cities",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "City filters for custom filtering. Repeat the parameter or use a "
            "comma-separated list."
        ),
    ),
    OpenApiParameter(
        "states",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "State filters for custom filtering. Repeat the parameter or use a "
            "comma-separated list."
        ),
    ),
    OpenApiParameter("page", OpenApiTypes.INT, OpenApiParameter.QUERY),
    OpenApiParameter("page_size", OpenApiTypes.INT, OpenApiParameter.QUERY),
]


class ServiceRequestSearchPagination(PageNumberPagination):
    """Page-number pagination with a configurable page size."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _query_list(request, name):
    """Read a repeatable query parameter, also accepting comma-separated values."""

    raw_values = request.query_params.getlist(name)
    if not raw_values:
        raw_values = request.query_params.getlist(f"{name}[]")

    values = []
    for raw in raw_values:
        if raw is None:
            continue
        raw = str(raw).strip()
        if not raw:
            continue

        if raw.startswith("["):
            try:
                decoded = json.loads(raw)
            except (TypeError, ValueError):
                decoded = [raw]
            if not isinstance(decoded, list):
                decoded = [decoded]
            parts = decoded
        else:
            parts = raw.split(",")

        for part in parts:
            part = str(part).strip()
            if part and part not in values:
                values.append(part)
    return values


def _positive_int(value, name, default):
    """Validate a positive integer query parameter."""

    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError({name: "must be an integer."})
    if number < 1:
        raise ValidationError({name: "must be a positive integer."})
    return number


def _service_ids(request):
    """Parse and validate the optional `services` filter."""

    raw_values = _query_list(request, "services")
    ids = []
    for raw in raw_values:
        try:
            service_id = int(raw)
        except (TypeError, ValueError):
            raise ValidationError(
                {"services": f"invalid service id: {raw!r}."}
            )
        if service_id < 1:
            raise ValidationError(
                {"services": f"invalid service id: {raw!r}."}
            )
        if service_id not in ids:
            ids.append(service_id)

    if ids:
        existing = set(
            Service.objects.filter(pk__in=ids).values_list("pk", flat=True)
        )
        missing = [str(service_id) for service_id in ids if service_id not in existing]
        if missing:
            raise ValidationError(
                {"services": f"service not found: {', '.join(missing)}."}
            )
    return ids


def _providers_for_request(request):
    """Resolve the authenticated user's provider context."""

    admins = ProviderAdmin.objects.filter(user=request.user).select_related(
        "provider"
    )
    provider_param = request.query_params.get("provider") or request.query_params.get(
        "provider_id"
    )
    if provider_param not in (None, ""):
        try:
            provider_id = int(provider_param)
        except (TypeError, ValueError):
            raise ValidationError({"provider": "must be an integer."})
        admin = admins.filter(provider_id=provider_id).first()
        if admin is None:
            raise PermissionDenied(
                "provider context not found or not authorized for this user."
            )
        return [admin.provider]

    providers = [admin.provider for admin in admins]
    if not providers:
        raise PermissionDenied("provider context is required to search requests.")
    return providers


def _text_filter(search):
    """Build the free-text predicate across all searchable request fields."""

    if not search:
        return Q()

    predicate = (
        Q(service__name__icontains=search)
        | Q(title__icontains=search)
        | Q(description__icontains=search)
        | Q(city__icontains=search)
        | Q(state__icontains=search)
    )

    # A query such as "Sao Paulo, SP" or "Sao Paulo SP" should still match the
    # service area even though city and state are stored in separate columns.
    if "," in search:
        city, state = (part.strip() for part in search.split(",", 1))
        if city and state:
            predicate |= Q(city__icontains=city, state__icontains=state)
    else:
        parts = search.rsplit(" ", 1)
        if len(parts) == 2 and len(parts[1]) == 2:
            city, state = parts[0].strip(), parts[1].strip()
            if city and state:
                predicate |= Q(city__icontains=city, state__iexact=state)
    return predicate


def _location_filter(cities, states):
    """Combine multiple city/state values with OR inside each category.

    City and state categories are combined with AND so that a request must match
    both when both filters are supplied.
    """

    predicate = Q()
    if cities:
        city_predicate = Q()
        for city in cities:
            city_predicate |= Q(city__iexact=city)
        predicate &= city_predicate
    if states:
        state_predicate = Q()
        for state in states:
            state_predicate |= Q(state__iexact=state)
        predicate &= state_predicate
    return predicate


def _profile_filter(providers):
    """Build the profile predicate for one or more provider contexts."""

    predicate = Q()
    for provider in providers:
        specialty_ids = list(
            provider.specialties.values_list("service_id", flat=True)
        )
        areas = list(provider.service_areas.values_list("city", "state"))
        if not specialty_ids or not areas:
            continue

        area_predicate = Q()
        for city, state in areas:
            area_predicate |= Q(city__iexact=city, state__iexact=state)

        predicate |= Q(service_id__in=specialty_ids) & area_predicate
    return predicate


def _base_queryset(providers):
    """Eligible requests, excluding requests owned by the provider's users."""

    own_user_ids = ProviderAdmin.objects.filter(
        provider__in=providers
    ).values_list("user_id", flat=True)

    return (
        ServiceRequest.objects.select_related("service", "client")
        .filter(
            status=ServiceRequest.Status.OPEN,
            expires_at__gt=timezone.now(),
        )
        .exclude(bids__status=Bid.Status.ACCEPTED)
        .exclude(client_id__in=own_user_ids)
        .order_by("-created_at", "-id")
    )


def search_service_requests(request, require_provider=True):
    """Shared implementation for the provider service request search endpoints."""

    providers = _providers_for_request(request) if require_provider else []

    expire_overdue_requests()

    filter_mode = (request.query_params.get("filter") or FILTER_NONE).strip().lower()
    if filter_mode not in FILTER_MODES:
        raise ValidationError(
            {"filter": f"must be one of: {', '.join(FILTER_MODES)}."}
        )

    # Validate custom service ids whenever they are supplied, even if the
    # selected mode ignores them for result filtering.
    service_ids = _service_ids(request)
    cities = _query_list(request, "cities")
    states = [state.upper() for state in _query_list(request, "states")]

    _positive_int(request.query_params.get("page"), "page", 1)
    page_size = _positive_int(
        request.query_params.get("page_size"), "page_size", 20
    )

    queryset = _base_queryset(providers)

    if filter_mode == FILTER_PROFILE:
        profile_predicate = _profile_filter(providers)
        if not profile_predicate:
            queryset = queryset.none()
        else:
            queryset = queryset.filter(profile_predicate)
    elif filter_mode == FILTER_CUSTOM:
        if service_ids:
            queryset = queryset.filter(service_id__in=service_ids)
        location_predicate = _location_filter(cities, states)
        if location_predicate:
            queryset = queryset.filter(location_predicate)
    # FILTER_NONE deliberately ignores profile attributes and custom filters.

    search = (
        request.query_params.get("search")
        or request.query_params.get("q")
        or ""
    ).strip()
    if search:
        queryset = queryset.filter(_text_filter(search))

    paginator = ServiceRequestSearchPagination()
    paginator.page_size = page_size
    try:
        page_items = paginator.paginate_queryset(queryset, request)
    except NotFound:
        raise ValidationError({"page": "invalid page number."})

    serializer = ServiceRequestSearchSerializer(page_items, many=True)
    return paginator.get_paginated_response(serializer.data)


@extend_schema(
    tags=["Marketplace"],
    summary="Search eligible service requests as a provider",
    description=(
        "Searches open, non-expired service requests that are still accepting "
        "bids. Requests published by the provider's own users are excluded and "
        "exact addresses are never returned. Supports `none`, `profile` and "
        "`custom` filtering modes."
    ),
    parameters=SEARCH_PARAMETERS,
    responses={200: ServiceRequestSearchSerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def service_request_search(request):
    return search_service_requests(request)
