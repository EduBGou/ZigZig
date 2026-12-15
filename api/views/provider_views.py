"""Provider profile and administrator views."""

from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import serializers
from ..models import Provider, ProviderAdmin
from ..permissions import IsProviderAdmin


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
