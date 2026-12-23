"""Shared helper functions for service request, marketplace and bid views."""

import json
from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.exceptions import (
    PermissionDenied,
    ValidationError as DRFValidationError,
)
from rest_framework.response import Response

from .. import serializers
from ..models import (
    Bid,
    ProviderAdmin,
    RequestAttachment,
    RequestStatusHistory,
    RequestTimeWindow,
    Service,
    ServiceRequest,
)
from ..services.service_requests import close_if_expired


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
    active_bids = list(
        service_request.bids.filter(
            status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
        ).values_list("id", "provider_id")
    )
    updated = service_request.bids.filter(
        status__in=[Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW]
    ).update(
        status=Bid.Status.REQUIRES_REVIEW,
        requires_review=True,
        reviewed_at=None,
    )
    if updated:
        from ..models import Notification
        from ..services.notifications import notify_provider_admins

        for bid_id, provider_id in active_bids:
            notify_provider_admins(
                provider_id,
                Notification.Type.BID_NEEDS_REVIEW,
                data={
                    "service_request_id": service_request.id,
                    "bid_id": bid_id,
                    "provider_id": provider_id,
                    "version": service_request.version,
                },
                dedup_key=(
                    f"bid_needs_review:{bid_id}:v{service_request.version}"
                ),
                title="Bid needs review",
                body=(
                    f"{service_request.title} was updated; review your bid "
                    "before it can be accepted."
                ),
            )
    return updated
