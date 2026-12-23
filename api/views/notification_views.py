"""Device registration, notification inbox and preference views."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import serializers
from ..models import (
    Device,
    MatchAlertPreference,
    Notification,
    NotificationPreference,
    Provider,
    ProviderAdmin,
)


class NotificationPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _parse_bool(value, name):
    normalized = str(value).strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValidationError({name: "must be a boolean."})


@extend_schema(
    tags=["Notifications"],
    summary="Register or update a push device",
    description=(
        "Registers a device for the authenticated user. If `registration_id` "
        "already exists for another user, the device is reassigned."
    ),
    request=serializers.DeviceSerializer,
    responses={
        200: serializers.DeviceSerializer,
        201: serializers.DeviceSerializer,
        400: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def devices(request):
    serializer = serializers.DeviceSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    validated = dict(serializer.validated_data)
    now = timezone.now()

    with transaction.atomic():
        device = (
            Device.objects.select_for_update()
            .filter(registration_id=validated["registration_id"])
            .first()
        )
        created = device is None
        if created:
            device = Device.objects.create(
                user=request.user,
                last_seen_at=now,
                **validated,
            )
        else:
            device.user = request.user
            device.id_type = validated.get("id_type", device.id_type)
            device.platform = validated.get("platform", device.platform)
            device.last_seen_at = now
            device.save(
                update_fields=["user", "id_type", "platform", "last_seen_at"]
            )

    return Response(
        serializers.DeviceSerializer(device).data,
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@extend_schema(
    tags=["Notifications"],
    summary="Remove a push device",
    description="Use when logging out. Only the device owner can remove it.",
    responses={
        204: None,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def device_detail(request, id):
    device = get_object_or_404(Device, pk=id)
    if device.user_id != request.user.id:
        raise PermissionDenied("you can only remove your own devices.")
    device.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(
    tags=["Notifications"],
    summary="List the authenticated user's notifications",
    parameters=[
        OpenApiParameter(
            "unread",
            OpenApiTypes.BOOL,
            OpenApiParameter.QUERY,
            description="When true, return only unread notifications.",
        ),
        OpenApiParameter("page", OpenApiTypes.INT, OpenApiParameter.QUERY),
        OpenApiParameter("page_size", OpenApiTypes.INT, OpenApiParameter.QUERY),
    ],
    responses={200: serializers.NotificationSerializer(many=True)},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notifications(request):
    queryset = Notification.objects.filter(recipient=request.user)
    unread = request.query_params.get("unread")
    if unread not in (None, ""):
        if _parse_bool(unread, "unread"):
            queryset = queryset.filter(read_at__isnull=True)

    paginator = NotificationPagination()
    page = paginator.paginate_queryset(queryset, request)
    return paginator.get_paginated_response(
        serializers.NotificationSerializer(page, many=True).data
    )


@extend_schema(
    tags=["Notifications"],
    summary="Count the authenticated user's unread notifications",
    responses={200: serializers.UnreadCountSerializer},
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notifications_unread_count(request):
    count = Notification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ).count()
    return Response({"unread_count": count})


@extend_schema(
    tags=["Notifications"],
    summary="Mark a notification as read",
    request=None,
    responses={
        200: serializers.NotificationSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def notification_read(request, id):
    notification = get_object_or_404(Notification, pk=id)
    if notification.recipient_id != request.user.id:
        raise PermissionDenied("you can only access your own notifications.")
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
    return Response(serializers.NotificationSerializer(notification).data)


@extend_schema(
    tags=["Notifications"],
    summary="Mark all notifications as read",
    request=None,
    responses={200: serializers.NotificationReadAllResultSerializer},
)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def notifications_read_all(request):
    updated = Notification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())
    return Response(
        {
            "detail": "all notifications marked as read.",
            "updated": updated,
        }
    )


@extend_schema(
    methods=["GET"],
    tags=["Notifications"],
    summary="Retrieve notification preferences",
    responses={200: serializers.NotificationPreferenceSerializer},
)
@extend_schema(
    methods=["PATCH"],
    tags=["Notifications"],
    summary="Update notification preferences",
    request=serializers.NotificationPreferenceSerializer,
    responses={
        200: serializers.NotificationPreferenceSerializer,
        400: serializers.DetailSerializer,
    },
)
@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def user_notification_preferences(request):
    preference, _ = NotificationPreference.objects.get_or_create(
        user=request.user
    )
    if request.method == "PATCH":
        serializer = serializers.NotificationPreferenceSerializer(
            preference,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
    return Response(
        serializers.NotificationPreferenceSerializer(preference).data
    )


@extend_schema(
    methods=["GET"],
    tags=["Notifications"],
    summary="Retrieve a provider's match alert preferences",
    responses={
        200: serializers.MatchAlertPreferenceSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@extend_schema(
    methods=["PATCH"],
    tags=["Notifications"],
    summary="Update a provider's match alert preferences",
    request=serializers.MatchAlertPreferenceSerializer,
    responses={
        200: serializers.MatchAlertPreferenceSerializer,
        400: serializers.DetailSerializer,
        403: serializers.DetailSerializer,
        404: serializers.DetailSerializer,
    },
)
@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def provider_match_alert_preferences(request, id):
    provider = get_object_or_404(Provider, pk=id)
    if not ProviderAdmin.objects.filter(
        user=request.user, provider=provider
    ).exists():
        raise PermissionDenied(
            "only provider admins can manage match alert preferences."
        )

    preference, _ = MatchAlertPreference.objects.get_or_create(
        provider=provider
    )
    if request.method == "PATCH":
        serializer = serializers.MatchAlertPreferenceSerializer(
            preference,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
    return Response(
        serializers.MatchAlertPreferenceSerializer(preference).data
    )


provider_notification_preferences = provider_match_alert_preferences
