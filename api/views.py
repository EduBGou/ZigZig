import json
from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.db.models.deletion import ProtectedError
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import (
    PermissionDenied,
    ValidationError as DRFValidationError,
)
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from . import serializers
from .models import (
    Bid,
    Booking,
    Provider,
    ProviderAdmin,
    RequestAttachment,
    RequestStatusHistory,
    RequestTimeWindow,
    Service,
    ServiceRequest,
)
from .permissions import IsProviderAdmin
from .services.service_requests import close_if_expired, expire_overdue_requests

User = get_user_model()


def _tokens_for(user):
    token = RefreshToken.for_user(user)
    return {"refresh": str(token), "access": str(token.access_token)}


# --- Auth and users ---
@extend_schema(
    tags=["Authentication"],
    summary="Register a new user",
    auth=[],
    request=serializers.RegisterSerializer,
    responses={
        201: serializers.RegisterResponseSerializer,
        400: serializers.DetailSerializer,
        409: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([AllowAny])
def register(request: HttpRequest):
    email = (request.data.get("email") or "").strip().lower()
    username = (request.data.get("username") or "").strip()
    password = request.data.get("password") or ""
    name = (request.data.get("name") or "").strip()

    if not email or not username or not password:
        return Response(
            {"detail": "email, username and password are required."},
            status=400,
        )
    if User.objects.filter(email=email).exists():
        return Response({"detail": "email already registered."}, status=409)
    if User.objects.filter(username__iexact=username).exists():
        return Response({"detail": "username already taken."}, status=409)

    try:
        UnicodeUsernameValidator()(username)
        validate_password(password)
    except ValidationError as e:
        return Response({"detail": e.messages}, status=400)

    user = User.objects.create_user(
        email=email,
        username=username,
        password=password,
        name=name,
    )
    return Response(
        {
            "user": {"id": user.id, "email": user.email, "username": user.username},
            **_tokens_for(user),
        },
        status=201,
    )


@extend_schema(
    tags=["Authentication"],
    summary="Log in and obtain a JWT token pair",
    auth=[],
    request=serializers.LoginSerializer,
    responses={
        200: serializers.TokenPairSerializer,
        401: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([AllowAny])
def login(request: HttpRequest):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""

    user = authenticate(request, username=email, password=password)
    if user is None:
        return Response({"detail": "invalid credentials."}, status=401)

    return Response(_tokens_for(user))


@extend_schema(
    tags=["Authentication"],
    summary="Refresh an access token",
    auth=[],
    request=serializers.RefreshRequestSerializer,
    responses={
        200: serializers.TokenPairSerializer,
        401: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([AllowAny])
def refresh(request: HttpRequest):
    serializer = TokenRefreshSerializer(data=request.data)
    try:
        serializer.is_valid(raise_exception=True)
    except TokenError as e:
        raise InvalidToken(e.args[0])
    return Response(serializer.validated_data)


@extend_schema(
    tags=["Authentication"],
    summary="Blacklist a refresh token",
    auth=[],
    request=serializers.LogoutRequestSerializer,
    responses={
        200: serializers.DetailSerializer,
        400: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([AllowAny])
def logout(request):
    token = request.data.get("refresh")
    if not token:
        return Response({"detail": "refresh token is required."}, status=400)

    try:
        RefreshToken(token).blacklist()
    except TokenError:
        return Response({"detail": "invalid or expired refresh token."}, status=400)

    return Response({"detail": "logged out."})


@extend_schema(
    methods=["GET"],
    tags=["Users"],
    summary="Retrieve the authenticated user",
    responses={200: serializers.CurrentUserSerializer},
)
@extend_schema(
    methods=["PATCH"],
    tags=["Users"],
    summary="Update the authenticated user",
    description="Not implemented yet; returns HTTP 501.",
    request=None,
    responses={501: serializers.DetailSerializer},
)
@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def me(request):
    if request.method == "PATCH":
        return _not_implemented(request)
    return Response(
        {
            "id": request.user.id,
            "email": request.user.email,
            "username": request.user.username,
        }
    )


# --- Catalog (public) ---
def categories(request):
    return JsonResponse({"categories": []})


def services(request):
    return JsonResponse([], safe=False)


def service_detail(request, id):
    return JsonResponse({"id": id})


# --- Provider profiles ---
def _provider_queryset():
    return Provider.objects.prefetch_related("admins__user")


def _ensure_provider_admin(user, provider):
    if not ProviderAdmin.objects.filter(user=user, provider=provider).exists():
        raise PermissionDenied("only provider admins can perform this action.")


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


# --- Service requests, marketplace and bids ---
def _not_implemented(request, **kwargs):
    return JsonResponse({"detail": "not implemented."}, status=501)


def provider_specialties(request, id):
    return _not_implemented(request)


def provider_service_areas(request, id):
    return _not_implemented(request)


def provider_notification_preferences(request, id):
    return _not_implemented(request)


_DATETIME_FIELD = drf_serializers.DateTimeField()


def _parse_datetime(value):
    if isinstance(value, str) and len(value.strip()) == 10:
        value = f"{value.strip()}T00:00:00"
    try:
        return _DATETIME_FIELD.run_validation(value)
    except (drf_serializers.ValidationError, TypeError, ValueError):
        raise DRFValidationError(
            {"time_windows": f"invalid datetime value: {value!r}."}
        )


def _normalise_time_windows(raw):
    """Accept a JSON list or form-encoded JSON string of preferred windows."""
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raise DRFValidationError({"time_windows": "must be a JSON list."})
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise DRFValidationError({"time_windows": "must be a list of windows."})

    windows = []
    for item in raw:
        if not isinstance(item, dict):
            raise DRFValidationError({"time_windows": "each window must be an object."})
        start = (
            item.get("window_start")
            or item.get("start")
            or item.get("start_datetime")
            or item.get("start_time")
            or item.get("preferred_start")
            or item.get("from")
        )
        end = (
            item.get("window_end")
            or item.get("end")
            or item.get("end_datetime")
            or item.get("end_time")
            or item.get("preferred_end")
            or item.get("to")
        )
        if start is None or end is None:
            raise DRFValidationError(
                {"time_windows": "window_start and window_end are required."}
            )
        start = _parse_datetime(start)
        end = _parse_datetime(end)
        if end <= start:
            raise DRFValidationError(
                {"time_windows": "window_end must be after window_start."}
            )
        windows.append((start, end))
    return windows


def _replace_time_windows(service_request, windows):
    service_request.time_windows.all().delete()
    RequestTimeWindow.objects.bulk_create(
        [
            RequestTimeWindow(
                service_request=service_request,
                window_start=start,
                window_end=end,
            )
            for start, end in windows
        ]
    )


def _attachment_files(request):
    files = []
    keys = set()
    if hasattr(request.FILES, "keys"):
        keys.update(request.FILES.keys())
    for key in (
        "attachments",
        "attachment",
        "photos",
        "files",
        "attachments[]",
        "photos[]",
    ):
        keys.add(key)

    seen = set()
    for key in keys:
        if hasattr(request.FILES, "getlist"):
            candidates = request.FILES.getlist(key)
        elif key in request.FILES:
            candidates = [request.FILES[key]]
        else:
            candidates = []
        for uploaded in candidates:
            marker = id(uploaded)
            if marker in seen:
                continue
            seen.add(marker)
            files.append(uploaded)
    return files


def _apply_attachments(request, service_request):
    files = _attachment_files(request)
    if not files:
        return False

    captions = []
    if hasattr(request.data, "getlist"):
        captions = request.data.getlist("attachment_captions") or request.data.getlist(
            "captions"
        )
    RequestAttachment.objects.bulk_create(
        [
            RequestAttachment(
                service_request=service_request,
                file=uploaded,
                caption=captions[index] if index < len(captions) else "",
            )
            for index, uploaded in enumerate(files)
        ]
    )
    return True


def _prepare_request_data(request):
    data = request.data.copy()

    location = data.get("location")
    if isinstance(location, str):
        try:
            location = json.loads(location)
        except (TypeError, ValueError):
            location = None
    if isinstance(location, dict):
        for source, target in {
            "city": "city",
            "state": "state",
            "neighborhood": "neighborhood",
            "neighbourhood": "neighborhood",
            "postal_code": "postal_code",
            "zip_code": "postal_code",
            "address": "address_line",
            "address_line": "address_line",
            "street_address": "address_line",
            "latitude": "latitude",
            "longitude": "longitude",
        }.items():
            if source in location and not data.get(target):
                data[target] = location[source]

    if "service_id" in data and not data.get("service"):
        data["service"] = data.get("service_id")

    service_value = data.get("service")
    if isinstance(service_value, str) and not service_value.strip().isdigit():
        service_object = Service.objects.filter(
            name__iexact=service_value.strip()
        ).first()
        if service_object is not None:
            data["service"] = service_object.id

    if not data.get("service"):
        for field in ("category", "service_category", "service_type"):
            category_value = data.get(field)
            if category_value:
                service_object = Service.objects.filter(category=category_value).first()
                if service_object is not None:
                    data["service"] = service_object.id
                break

    aliases = {
        "address": "address_line",
        "street_address": "address_line",
        "zip_code": "postal_code",
        "postal": "postal_code",
        "flexible": "flexible_schedule",
        "expiration_date": "expires_at",
        "expires_on": "expires_at",
    }
    for source, target in aliases.items():
        if source in data and not data.get(target):
            data[target] = data.get(source)

    expires_at = data.get("expires_at")
    if isinstance(expires_at, str) and len(expires_at.strip()) == 10:
        data["expires_at"] = f"{expires_at.strip()}T00:00:00"

    for field in ("expires_in_days", "valid_for_days"):
        if field in data and not data.get("expires_at"):
            try:
                days = int(data.get(field))
            except (TypeError, ValueError):
                raise DRFValidationError({field: "must be an integer."})
            data["expires_at"] = timezone.now() + timedelta(days=days)
    return data


def _time_windows_present(request):
    return any(
        key in request.data or key in request.FILES
        for key in ("time_windows", "preferred_time_windows", "available_time_windows")
    )


def _request_time_windows(request):
    for key in ("time_windows", "preferred_time_windows", "available_time_windows"):
        if key in request.data:
            return _normalise_time_windows(request.data.get(key))
        if key in request.FILES:
            return _normalise_time_windows(request.FILES.get(key))
    return None


def _request_queryset():
    return ServiceRequest.objects.select_related("client", "service").prefetch_related(
        "time_windows",
        "attachments",
        "bids__provider",
    )


def _record_status(service_request, previous_status, new_status, user=None):
    RequestStatusHistory.objects.create(
        service_request=service_request,
        previous_status=previous_status or "",
        new_status=new_status,
        changed_by=user,
    )


def _is_provider_admin(user, provider):
    return ProviderAdmin.objects.filter(user=user, provider=provider).exists()


def _is_awarded_provider(user, service_request):
    return service_request.bids.filter(
        status=Bid.Status.ACCEPTED, provider__admins__user=user
    ).exists()


def _request_has_accepted_bid(service_request):
    return service_request.bids.filter(status=Bid.Status.ACCEPTED).exists()


def _get_owned_request(user, request_id):
    service_request = get_object_or_404(_request_queryset(), pk=request_id)
    close_if_expired(service_request, changed_by=user)
    if service_request.client_id != user.id:
        raise PermissionDenied(
            "only the client who published this request can do this."
        )
    return service_request


def _request_response(
    service_request,
    include_private=True,
    include_bids=False,
    status_code=status.HTTP_200_OK,
):
    serializer = serializers.ServiceRequestSerializer(
        service_request,
        context={
            "include_private": include_private,
            "include_bids": include_bids,
        },
    )
    return Response(serializer.data, status=status_code)


def _mark_bids_for_review(service_request):
    return service_request.bids.filter(
        status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
    ).update(
        status=Bid.Status.REQUIRES_REVIEW,
        requires_review=True,
        reviewed_at=None,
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

    return _bid_response(bid, status_code=status.HTTP_201_CREATED)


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
        "Accepts JSON or multipart/form-data. Time windows and attachments may be "
        "sent as nested fields or as a JSON-encoded string in multipart requests. "
        "Defaults to an expiry 30 days from now when `expires_at` is omitted."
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
        windows = _request_time_windows(request)
        serializer = serializers.ServiceRequestSerializer(
            data=_prepare_request_data(request)
        )
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            service_request = serializer.save(client=request.user)
            if windows is not None:
                _replace_time_windows(service_request, windows)
            _apply_attachments(request, service_request)
            _record_status(
                service_request,
                previous_status="",
                new_status=ServiceRequest.Status.OPEN,
                user=request.user,
            )
            close_if_expired(service_request, changed_by=request.user)

        service_request = _request_queryset().get(pk=service_request.pk)
        return _request_response(
            service_request,
            include_private=True,
            include_bids=True,
            status_code=status.HTTP_201_CREATED,
        )

    expire_overdue_requests()
    queryset = _request_queryset().filter(client=request.user)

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
            ServiceRequest.objects.select_for_update().select_related(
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

        windows = None
        if _time_windows_present(request):
            windows = _request_time_windows(request)

        serializer = serializers.ServiceRequestSerializer(
            service_request,
            data=_prepare_request_data(request),
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        scalar_changed = bool(serializer.validated_data)
        serializer.save()

        nested_changed = _apply_attachments(request, service_request)
        if windows is not None:
            _replace_time_windows(service_request, windows)
            nested_changed = True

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
    with transaction.atomic():
        service_request = get_object_or_404(
            ServiceRequest.objects.select_for_update().select_related(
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
        Booking.objects.get_or_create(
            bid=bid,
            kind=Booking.Kind.EXECUTION,
            defaults={
                "service_request": service_request,
                "start_datetime": bid.proposed_start,
                "end_datetime": bid.proposed_end,
                "warranty_terms": bid.warranty_terms,
            },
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

    return _bid_response(bid)


def matches(request):
    return _not_implemented(request)


def match_dismiss(request, id):
    return _not_implemented(request)


def service_request_messages(request, id):
    return _not_implemented(request)


def bid_quotes(request, id):
    return _not_implemented(request)


def quote_accept(request, id):
    return _not_implemented(request)


def quote_reject(request, id):
    return _not_implemented(request)


def booking_payments(request, id):
    return _not_implemented(request)


def payment_detail(request, id):
    return _not_implemented(request)


def booking_confirm_completion(request, id):
    return _not_implemented(request)


def booking_report_issue(request, id):
    return _not_implemented(request)


def booking_warranty_claims(request, id):
    return _not_implemented(request)


def warranty_claim_detail(request, id):
    return _not_implemented(request)


def warranty_claim_respond(request, id):
    return _not_implemented(request)


def warranty_claim_resolve(request, id):
    return _not_implemented(request)


def bookings(request):
    return _not_implemented(request)


def booking_detail(request, id):
    return _not_implemented(request)


def booking_cancel(request, id):
    return _not_implemented(request)


def booking_mark_complete(request, id):
    return _not_implemented(request)


def service_request_review(request, id):
    return _not_implemented(request)


def notifications(request):
    return _not_implemented(request)


def notification_read(request, id):
    return _not_implemented(request)


def notifications_read_all(request):
    return _not_implemented(request)
