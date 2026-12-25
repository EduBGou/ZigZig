"""Provider-facing service request search implementation.

The public entry point is ``GET /marketplace/requests`` (see
``marketplace_views.marketplace_requests``). This module holds the shared
query builder used by that endpoint.

Filtering is orthogonal: every supplied filter is combined with AND. The
optional ``only_matching=true`` flag is an additive preset that restricts
results to the authenticated provider's specialties and service areas; it
requires a provider-admin context and is combined with any explicit filters.
"""

import json
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination

from ..models import Bid, ProviderAdmin, Service, ServiceRequest
from ..serializers import ServiceRequestSearchSerializer
from ..services.service_requests import expire_overdue_requests


SEARCH_PARAMETERS = [
    OpenApiParameter(
        "search",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description=(
            "Free-text query matched against the service title, request title, "
            "request description, city and state. `q` is accepted as an alias."
        ),
    ),
    OpenApiParameter(
        "q",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Alias for `search`.",
    ),
    OpenApiParameter(
        "only_matching",
        OpenApiTypes.BOOL,
        OpenApiParameter.QUERY,
        description=(
            "When true, restrict results to the provider's specialties and "
            "service areas. Requires a provider-admin context and is combined "
            "with any explicit filters."
        ),
    ),
    OpenApiParameter(
        "provider",
        OpenApiTypes.INT,
        OpenApiParameter.QUERY,
        description=(
            "Provider id used as the context for `only_matching` and own-request "
            "exclusion. Defaults to all providers managed by the user. "
            "`provider_id` is accepted as an alias."
        ),
    ),
    OpenApiParameter(
        "services",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "Service ids to filter by. Repeat the parameter or use a "
            "comma-separated list."
        ),
    ),
    OpenApiParameter(
        "service",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Single service id or exact service name.",
    ),
    OpenApiParameter(
        "cities",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "City filters. Repeat the parameter or use a comma-separated list. "
            "Matched case-insensitively."
        ),
    ),
    OpenApiParameter(
        "city",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Single city filter.",
    ),
    OpenApiParameter(
        "states",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        many=True,
        description=(
            "State filters. Repeat the parameter or use a comma-separated list."
        ),
    ),
    OpenApiParameter(
        "state",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Single state filter.",
    ),
    OpenApiParameter(
        "category",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Service category slug.",
    ),
    OpenApiParameter(
        "neighborhood",
        OpenApiTypes.STR,
        OpenApiParameter.QUERY,
        description="Case-insensitive partial match.",
    ),
    OpenApiParameter("min_budget", OpenApiTypes.DECIMAL, OpenApiParameter.QUERY),
    OpenApiParameter("max_budget", OpenApiTypes.DECIMAL, OpenApiParameter.QUERY),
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


def _boolean(value, name, default=False):
    """Validate a boolean query parameter."""

    if value in (None, ""):
        return default
    normalized = str(value).strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValidationError({name: "must be a boolean."})


def _decimal(value, name):
    """Validate an optional decimal query parameter."""

    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({name: "must be a number."})
    if not number.is_finite():
        raise ValidationError({name: "must be a number."})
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


def _providers_for_request(request, required=False):
    """Resolve the authenticated user's provider context.

    When ``required`` is true (``only_matching=true``) a provider-admin context
    is mandatory. Otherwise the endpoint is open to any authenticated user and
    returns an empty list when the user manages no providers.
    """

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
    if required and not providers:
        raise PermissionDenied(
            "provider context is required for only_matching."
        )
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

    queryset = (
        ServiceRequest.objects.select_related("service", "client")
        .filter(
            kind=ServiceRequest.Kind.PUBLIC_SERVICE,
            status=ServiceRequest.Status.OPEN,
            expires_at__gt=timezone.now(),
        )
        .exclude(bids__status=Bid.Status.ACCEPTED)
        .order_by("-created_at", "-id")
    )
    if providers:
        own_user_ids = ProviderAdmin.objects.filter(
            provider__in=providers
        ).values_list("user_id", flat=True)
        queryset = queryset.exclude(client_id__in=own_user_ids)
    return queryset


def _collect_locations(request):
    """Merge repeatable and single-value city/state filters."""

    cities = _query_list(request, "cities")
    city = (request.query_params.get("city") or "").strip()
    if city and city.lower() not in {item.lower() for item in cities}:
        cities.append(city)

    states = [state.upper() for state in _query_list(request, "states")]
    state = (request.query_params.get("state") or "").strip().upper()
    if state and state not in states:
        states.append(state)
    return cities, states


def search_service_requests(request):
    """Shared implementation for the marketplace request search endpoint."""

    expire_overdue_requests()

    only_matching = _boolean(
        request.query_params.get("only_matching"), "only_matching"
    )
    providers = _providers_for_request(request, required=only_matching)

    # Validate filters even when only_matching narrows results further.
    service_ids = _service_ids(request)
    service_param = (request.query_params.get("service") or "").strip()
    service_name = ""
    service_id_param = None
    if service_param:
        if service_param.isdigit():
            service_id_param = int(service_param)
        else:
            service_name = service_param

    cities, states = _collect_locations(request)
    category = request.query_params.get("category") or request.query_params.get(
        "service_category"
    )
    neighborhood = (request.query_params.get("neighborhood") or "").strip()
    min_budget = _decimal(request.query_params.get("min_budget"), "min_budget")
    max_budget = _decimal(request.query_params.get("max_budget"), "max_budget")

    _positive_int(request.query_params.get("page"), "page", 1)
    page_size = _positive_int(
        request.query_params.get("page_size"), "page_size", 20
    )

    queryset = _base_queryset(providers)

    if only_matching:
        profile_predicate = _profile_filter(providers)
        if not profile_predicate:
            queryset = queryset.none()
        else:
            queryset = queryset.filter(profile_predicate)

    if service_ids:
        queryset = queryset.filter(service_id__in=service_ids)
    if service_id_param is not None:
        queryset = queryset.filter(service_id=service_id_param)
    if service_name:
        queryset = queryset.filter(service__name__iexact=service_name)
    if category:
        queryset = queryset.filter(service__category=category)
    if neighborhood:
        queryset = queryset.filter(neighborhood__icontains=neighborhood)

    location_predicate = _location_filter(cities, states)
    if location_predicate:
        queryset = queryset.filter(location_predicate)

    if max_budget is not None:
        queryset = queryset.filter(
            Q(budget_min__isnull=True) | Q(budget_min__lte=max_budget)
        )
    if min_budget is not None:
        queryset = queryset.filter(
            Q(budget_max__isnull=True) | Q(budget_max__gte=min_budget)
        )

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
