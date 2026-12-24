"""Placeholder views for endpoints that are not implemented yet."""

from django.http import JsonResponse


def _not_implemented(request, **kwargs):
    return JsonResponse({"detail": "not implemented."}, status=501)


def provider_notification_preferences(request, id):
    return _not_implemented(request)


def matches(request):
    return _not_implemented(request)


def match_dismiss(request, id):
    return _not_implemented(request)


def service_request_messages(request, id):
    return _not_implemented(request)
