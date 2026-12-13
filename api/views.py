from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from . import serializers
from .models import Provider, ProviderAdmin
from .permissions import IsProviderAdmin

User = get_user_model()


def _tokens_for(user):
    token = RefreshToken.for_user(user)
    return {"refresh": str(token), "access": str(token.access_token)}


# --- Auth and users ---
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


@api_view(["POST"])
@permission_classes([AllowAny])
def login(request: HttpRequest):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""

    user = authenticate(request, username=email, password=password)
    if user is None:
        return Response({"detail": "invalid credentials."}, status=401)

    return Response(_tokens_for(user))


@api_view(["POST"])
@permission_classes([AllowAny])
def refresh(request: HttpRequest):
    serializer = TokenRefreshSerializer(data=request.data)
    try:
        serializer.is_valid(raise_exception=True)
    except TokenError as e:
        raise InvalidToken(e.args[0])
    return Response(serializer.validated_data)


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

    def get(self, request):
        providers = _provider_queryset().all()
        return Response(serializers.ProviderSerializer(providers, many=True).data)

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

    def get(self, request, id):
        provider = self.get_object(id)
        return Response(serializers.ProviderSerializer(provider).data)

    def patch(self, request, id):
        provider = self.get_object(id)
        self.check_object_permissions(request, provider)

        serializer = serializers.ProviderSerializer(
            provider, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializers.ProviderSerializer(provider).data)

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

    def get(self, request, id):
        provider = self.get_provider(id)
        admins = provider.admins.select_related("user").all()
        return Response(serializers.ProviderAdminSerializer(admins, many=True).data)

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


# --- v2 domain stubs (not implemented yet) ---
def _not_implemented(request, **kwargs):
    return JsonResponse({"detail": "not implemented."}, status=501)


def provider_specialties(request, id):
    return _not_implemented(request)


def provider_service_areas(request, id):
    return _not_implemented(request)


def provider_notification_preferences(request, id):
    return _not_implemented(request)


def marketplace_requests(request):
    return _not_implemented(request)


def marketplace_request_detail(request, id):
    return _not_implemented(request)


def matches(request):
    return _not_implemented(request)


def match_dismiss(request, id):
    return _not_implemented(request)


def service_requests(request):
    return _not_implemented(request)


def service_request_detail(request, id):
    return _not_implemented(request)


def service_request_cancel(request, id):
    return _not_implemented(request)


def service_request_history(request, id):
    return _not_implemented(request)


def service_request_bids(request, id):
    return _not_implemented(request)


def bid_detail(request, id):
    return _not_implemented(request)


def bid_revise(request, id):
    return _not_implemented(request)


def bid_withdraw(request, id):
    return _not_implemented(request)


def bid_accept(request, id):
    return _not_implemented(request)


def bid_reject(request, id):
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
