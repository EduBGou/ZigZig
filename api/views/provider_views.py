"""Provider profile and administrator views."""

from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import serializers
from ..models import (
    Provider,
    ProviderAdmin,
    ProviderServiceArea,
    ProviderSpecialty,
    Service,
)
from ..permissions import IsProviderAdmin


# --- Provider profiles ---
def _provider_queryset():
    return Provider.objects.prefetch_related(
        "admins__user",
        "specialties__service",
        "service_areas",
    )


def _ensure_provider_admin(user, provider):
    if not ProviderAdmin.objects.filter(user=user, provider=provider).exists():
        raise PermissionDenied("only provider admins can perform this action.")


# --- Provider specialties and service areas ---
def _as_items(data, list_keys):
    """Return (items, was_bulk) accepting a single object, a list or a wrapper."""
    if isinstance(data, list):
        return data, True
    if isinstance(data, dict):
        for key in list_keys:
            value = data.get(key)
            if isinstance(value, list):
                return value, True
    return [data], False


def _coerce_reference(raw):
    """Unwrap nested references such as {"service": {"id": 1}}."""
    if isinstance(raw, dict):
        for key in ("service_id", "id", "service", "name"):
            if raw.get(key) not in (None, ""):
                return _coerce_reference(raw[key])
        return None
    return raw


def _resolve_service(raw):
    if isinstance(raw, dict):
        for key in ("service_id", "service", "service_name", "name", "id"):
            if raw.get(key) not in (None, ""):
                raw = raw[key]
                break
    raw = _coerce_reference(raw)

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise ValidationError({"service": "service is required."})
    if isinstance(raw, bool):
        raise ValidationError({"service": "invalid service."})

    if isinstance(raw, int) or (isinstance(raw, str) and raw.strip().isdigit()):
        try:
            return Service.objects.get(pk=int(raw))
        except (Service.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"service": "service not found."})

    service = Service.objects.filter(name__iexact=str(raw).strip()).first()
    if service is None:
        raise ValidationError({"service": "service not found."})
    return service


def _resolve_area(raw):
    if isinstance(raw, dict):
        nested = raw.get("service_area") or raw.get("area") or raw.get("location")
        if isinstance(nested, dict):
            raw = {**nested, **{k: v for k, v in raw.items() if k not in ("service_area", "area", "location")}}
        city = raw.get("city") or raw.get("city_name") or raw.get("municipality")
        state = raw.get("state") or raw.get("state_code") or raw.get("uf")
    elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
        city, state = raw[0], raw[1]
    elif isinstance(raw, str) and "/" in raw:
        city, state = raw.rsplit("/", 1)
    else:
        city = state = None

    city = str(city).strip() if city is not None else ""
    state = str(state).strip().upper() if state is not None else ""

    if not city:
        raise ValidationError({"city": "city is required."})
    if len(city) > 100:
        raise ValidationError({"city": "city must be at most 100 characters."})
    if len(state) != 2 or not state.isalpha():
        raise ValidationError({"state": "state must be a two-letter code."})
    return city, state


class ProviderSpecialtiesView(APIView):
    """
    GET    /providers/{id}/specialties - list declared specialties (public).
    POST   /providers/{id}/specialties - add one or more specialties (admin only).
    DELETE /providers/{id}/specialties - remove a specialty (admin only).
    """

    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_provider(self, id):
        return get_object_or_404(Provider, pk=id)

    @extend_schema(
        tags=["Providers"],
        summary="List a provider's specialties",
        auth=[],
        responses=serializers.ProviderSpecialtySerializer(many=True),
    )
    def get(self, request, id):
        provider = self.get_provider(id)
        specialties = provider.specialties.select_related("service").all()
        return Response(
            serializers.ProviderSpecialtySerializer(specialties, many=True).data
        )

    @extend_schema(
        tags=["Providers"],
        summary="Add provider specialties",
        description=(
            "Identify the service by `service_id`, `service` (id or name) or `name`. "
            "A list may be supplied to add several specialties at once. "
            "Provider Admins only."
        ),
        request=serializers.ProviderSpecialtyInputSerializer,
        responses={
            201: serializers.ProviderSpecialtySerializer,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
            409: serializers.DetailSerializer,
        },
    )
    def post(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        items, is_bulk = _as_items(request.data, ("specialties", "services"))
        services = []
        seen = set()
        for item in items:
            service = _resolve_service(item)
            if service.pk in seen or ProviderSpecialty.objects.filter(
                provider=provider, service=service
            ).exists():
                return Response(
                    {"detail": "provider already has this specialty."},
                    status=status.HTTP_409_CONFLICT,
                )
            seen.add(service.pk)
            services.append(service)

        with transaction.atomic():
            created = [
                ProviderSpecialty.objects.create(provider=provider, service=service)
                for service in services
            ]

        if is_bulk:
            return Response(
                serializers.ProviderSpecialtySerializer(created, many=True).data,
                status=status.HTTP_201_CREATED,
            )
        return Response(
            serializers.ProviderSpecialtySerializer(created[0]).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=["Providers"],
        summary="Remove a provider specialty",
        description=(
            "Identify the specialty by `specialty_id`, or the service by "
            "`service_id`, `service` (id or name) or `name`, in the query string "
            "or JSON body. Provider Admins only."
        ),
        parameters=[
            OpenApiParameter(
                "specialty_id",
                OpenApiTypes.INT,
                OpenApiParameter.QUERY,
                description="Id of the specialty association to remove.",
            ),
            OpenApiParameter(
                "service_id",
                OpenApiTypes.INT,
                OpenApiParameter.QUERY,
                description="Catalog service id to remove from the provider.",
            ),
            OpenApiParameter(
                "service",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                description="Catalog service id or name to remove.",
            ),
        ],
        responses={
            204: None,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
        },
    )
    def delete(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        payload = {}
        for field in ("specialty_id", "service_id", "service", "service_name", "name", "id"):
            value = request.query_params.get(field)
            if value in (None, ""):
                value = request.data.get(field)
            if value not in (None, ""):
                payload[field] = value

        specialty = None
        association_id = payload.get("specialty_id") or payload.get("id")
        if association_id not in (None, ""):
            try:
                specialty = provider.specialties.filter(pk=int(association_id)).first()
            except (TypeError, ValueError):
                raise ValidationError({"specialty_id": "invalid specialty id."})
        else:
            raw = (
                payload.get("service_id")
                or payload.get("service")
                or payload.get("service_name")
                or payload.get("name")
            )
            if raw in (None, ""):
                raise ValidationError(
                    {"service": "specialty_id, service_id or service is required."}
                )
            service = _resolve_service(raw)
            specialty = provider.specialties.filter(service=service).first()

        if specialty is None:
            return Response(
                {"detail": "specialty not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        specialty.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProviderServiceAreasView(APIView):
    """
    GET    /providers/{id}/service-areas - list service areas (public).
    POST   /providers/{id}/service-areas - add one or more areas (admin only).
    DELETE /providers/{id}/service-areas - remove a service area (admin only).
    """

    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_provider(self, id):
        return get_object_or_404(Provider, pk=id)

    @extend_schema(
        tags=["Providers"],
        summary="List a provider's service areas",
        auth=[],
        responses=serializers.ProviderServiceAreaSerializer(many=True),
    )
    def get(self, request, id):
        provider = self.get_provider(id)
        areas = provider.service_areas.all()
        return Response(
            serializers.ProviderServiceAreaSerializer(areas, many=True).data
        )

    @extend_schema(
        tags=["Providers"],
        summary="Add provider service areas",
        description=(
            "Supply `city` and `state`, or a nested `service_area`, `area` or "
            "`location` object. A list may be supplied to add several areas at "
            "once. Provider Admins only."
        ),
        request=serializers.ProviderServiceAreaInputSerializer,
        responses={
            201: serializers.ProviderServiceAreaSerializer,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
            409: serializers.DetailSerializer,
        },
    )
    def post(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        items, is_bulk = _as_items(request.data, ("service_areas", "areas"))
        resolved = []
        seen = set()
        for item in items:
            city, state = _resolve_area(item)
            key = (city.casefold(), state.casefold())
            if key in seen or provider.service_areas.filter(
                city__iexact=city, state__iexact=state
            ).exists():
                return Response(
                    {"detail": "provider already has this service area."},
                    status=status.HTTP_409_CONFLICT,
                )
            seen.add(key)
            resolved.append((city, state))

        with transaction.atomic():
            created = [
                ProviderServiceArea.objects.create(
                    provider=provider, city=city, state=state
                )
                for city, state in resolved
            ]

        if is_bulk:
            return Response(
                serializers.ProviderServiceAreaSerializer(created, many=True).data,
                status=status.HTTP_201_CREATED,
            )
        return Response(
            serializers.ProviderServiceAreaSerializer(created[0]).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=["Providers"],
        summary="Remove a provider service area",
        description=(
            "Identify the area by `service_area_id`, or by `city` and `state`, in "
            "the query string or JSON body. Provider Admins only."
        ),
        parameters=[
            OpenApiParameter(
                "service_area_id",
                OpenApiTypes.INT,
                OpenApiParameter.QUERY,
                description="Id of the service area association to remove.",
            ),
            OpenApiParameter(
                "city",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                description="City of the service area to remove.",
            ),
            OpenApiParameter(
                "state",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                description="Two-letter state code of the service area to remove.",
            ),
        ],
        responses={
            204: None,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
        },
    )
    def delete(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        payload = {}
        for field in ("service_area_id", "area_id", "id", "city", "state", "service_area", "area", "location"):
            value = request.query_params.get(field)
            if value in (None, ""):
                value = request.data.get(field)
            if value not in (None, ""):
                payload[field] = value

        area = None
        association_id = payload.get("service_area_id") or payload.get("area_id") or payload.get("id")
        if association_id not in (None, ""):
            try:
                area = provider.service_areas.filter(pk=int(association_id)).first()
            except (TypeError, ValueError):
                raise ValidationError({"service_area_id": "invalid service area id."})
        else:
            raw = {
                key: payload.get(key)
                for key in ("city", "state", "service_area", "area", "location")
                if payload.get(key) not in (None, "")
            }
            if not raw:
                raise ValidationError(
                    {"city": "service_area_id, city and state are required."}
                )
            city, state = _resolve_area(raw)
            area = provider.service_areas.filter(
                city__iexact=city, state__iexact=state
            ).first()

        if area is None:
            return Response(
                {"detail": "service area not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        area.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


provider_specialties = ProviderSpecialtiesView.as_view()
provider_service_areas = ProviderServiceAreasView.as_view()


class ProviderListCreateView(APIView):
    """
    GET  /providers  - public list of providers.
    POST /providers  - register a provider profile; the authenticated user becomes
                       its first Provider Admin.
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return [AllowAny()]

    @extend_schema(
        tags=["Providers"],
        summary="List provider profiles",
        auth=[],
        responses=serializers.ProviderSerializer(many=True),
    )
    def get(self, request):
        providers = _provider_queryset().all()
        return Response(serializers.ProviderSerializer(providers, many=True).data)

    @extend_schema(
        tags=["Providers"],
        summary="Register a provider profile",
        description=(
            "Creates a provider profile. The authenticated user becomes its first "
            "Provider Admin."
        ),
        request=serializers.ProviderSerializer,
        responses={
            201: serializers.ProviderSerializer,
            400: serializers.DetailSerializer,
        },
    )
    def post(self, request):
        serializer = serializers.ProviderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            provider = serializer.save()
            ProviderAdmin.objects.create(provider=provider, user=request.user)

        provider = _provider_queryset().get(pk=provider.pk)
        return Response(
            serializers.ProviderSerializer(provider).data,
            status=status.HTTP_201_CREATED,
        )


class ProviderDetailView(APIView):
    """
    GET    /providers/{id} - public provider profile.
    PATCH  /providers/{id} - update profile (Provider Admin only).
    DELETE /providers/{id} - delete profile (Provider Admin only).
    """

    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAuthenticated(), IsProviderAdmin()]

    def get_object(self, id):
        return get_object_or_404(_provider_queryset(), pk=id)

    @extend_schema(
        tags=["Providers"],
        summary="Retrieve a provider profile",
        auth=[],
        responses={200: serializers.ProviderSerializer, 404: serializers.DetailSerializer},
    )
    def get(self, request, id):
        provider = self.get_object(id)
        return Response(serializers.ProviderSerializer(provider).data)

    @extend_schema(
        tags=["Providers"],
        summary="Update a provider profile",
        description="Provider Admins only.",
        request=serializers.ProviderSerializer,
        responses={
            200: serializers.ProviderSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
        },
    )
    def patch(self, request, id):
        provider = self.get_object(id)
        self.check_object_permissions(request, provider)

        serializer = serializers.ProviderSerializer(
            provider, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializers.ProviderSerializer(provider).data)

    @extend_schema(
        tags=["Providers"],
        summary="Delete a provider profile",
        description="Provider Admins only. Fails with HTTP 409 if related records exist.",
        responses={
            204: None,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
            409: serializers.DetailSerializer,
        },
    )
    def delete(self, request, id):
        provider = self.get_object(id)
        self.check_object_permissions(request, provider)

        try:
            provider.delete()
        except ProtectedError:
            return Response(
                {"detail": "provider cannot be deleted while it has related records."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProviderAdminsView(APIView):
    """
    GET    /providers/{id}/admins - public list of the provider's admins.
    POST   /providers/{id}/admins - add an admin by user_id, email or username.
    DELETE /providers/{id}/admins - remove an admin (same identification fields,
                                     as JSON body or query parameters).
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_provider(self, id):
        return get_object_or_404(Provider, pk=id)

    @extend_schema(
        tags=["Providers"],
        summary="List a provider's administrators",
        auth=[],
        responses=serializers.ProviderAdminSerializer(many=True),
    )
    def get(self, request, id):
        provider = self.get_provider(id)
        admins = provider.admins.select_related("user").all()
        return Response(serializers.ProviderAdminSerializer(admins, many=True).data)

    @extend_schema(
        tags=["Providers"],
        summary="Add a provider administrator",
        description=(
            "Identify the user by `user_id`, `email` or `username`. "
            "Provider Admins only."
        ),
        request=serializers.ProviderAdminCreateSerializer,
        responses={
            201: serializers.ProviderAdminSerializer,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            409: serializers.DetailSerializer,
        },
    )
    def post(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        serializer = serializers.ProviderAdminCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        if ProviderAdmin.objects.filter(provider=provider, user=user).exists():
            return Response(
                {"detail": "user is already a provider admin."},
                status=status.HTTP_409_CONFLICT,
            )

        admin = ProviderAdmin.objects.create(provider=provider, user=user)
        return Response(
            serializers.ProviderAdminSerializer(admin).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        tags=["Providers"],
        summary="Remove a provider administrator",
        description=(
            "Identify the user by `user_id`, `email` or `username` in the query "
            "string or JSON body. A provider must keep at least one admin."
        ),
        parameters=[
            OpenApiParameter(
                "user_id",
                OpenApiTypes.INT,
                OpenApiParameter.QUERY,
                description="User id of the administrator to remove.",
            ),
            OpenApiParameter(
                "email",
                OpenApiTypes.EMAIL,
                OpenApiParameter.QUERY,
                description="Email of the administrator to remove.",
            ),
            OpenApiParameter(
                "username",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                description="Username of the administrator to remove.",
            ),
        ],
        responses={
            204: None,
            400: serializers.DetailSerializer,
            403: serializers.DetailSerializer,
            404: serializers.DetailSerializer,
            409: serializers.DetailSerializer,
        },
    )
    def delete(self, request, id):
        provider = self.get_provider(id)
        _ensure_provider_admin(request.user, provider)

        payload = {}
        for field in ("user_id", "email", "username"):
            value = request.query_params.get(field) or request.data.get(field)
            if value not in (None, ""):
                payload[field] = value

        serializer = serializers.ProviderAdminCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        admin = ProviderAdmin.objects.filter(provider=provider, user=user).first()
        if admin is None:
            return Response(
                {"detail": "user is not a provider admin."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if provider.admins.count() <= 1:
            return Response(
                {"detail": "provider must keep at least one admin."},
                status=status.HTTP_409_CONFLICT,
            )

        admin.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def provider_reviews(request, id):
    return JsonResponse([], safe=False)
