"""Placeholder views for endpoints that are not implemented yet."""

from django.http import JsonResponse


def _not_implemented(request, **kwargs):
    return JsonResponse({"detail": "not implemented."}, status=501)


def provider_specialties(request, id):
    return _not_implemented(request)


def provider_service_areas(request, id):
    return _not_implemented(request)


def provider_notification_preferences(request, id):
    return _not_implemented(request)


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
