import json

from django.http import JsonResponse
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken


# --- Auth and users ---
def register(request):
    pass


def login(request):
    pass


def refresh(request):
    pass


def logout(request):
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        payload = {}

    refresh = payload.get("refresh") or request.POST.get("refresh")
    if not refresh:
        return JsonResponse({"detail": "refresh token is required."}, status=400)

    try:
        RefreshToken(refresh).blacklist()
    except TokenError:
        return JsonResponse({"detail": "invalid or expired refresh token."}, status=400)

    return JsonResponse({"detail": "logged out."})


def me(request):
    if request.method == "GET":
        return JsonResponse({"id": None, "email": None})


# --- Catalog (public) ---
def categories(request):
    return JsonResponse({"categories": []})


def services(request):
    return JsonResponse([], safe=False)


def service_detail(request, id):
    return JsonResponse({"id": id})


def providers(request):
    return JsonResponse([], safe=False)


def provider_detail(request, id):
    if request.method == "GET":
        return JsonResponse({"id": id})
    pass


def provider_services(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)
    pass


def provider_reviews(request, id):
    return JsonResponse([], safe=False)


def provider_service_detail(request, id):
    if request.method == "GET":
        return JsonResponse({"id": id})
    pass


def availability(request, id):
    pass


# --- Provider management ---
def provider_admins(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def provider_professionals(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def professional_schedule(request, id):
    if request.method == "GET":
        return JsonResponse({"professional_id": id, "schedule": []})


def provider_teams(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def provider_executor_units(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def provider_service_pricing(request, id):
    pass


def provider_service_executor_units(request, id):
    pass


# --- Requests, quotes and history ---
def service_requests(request):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def service_request_detail(request, id):
    return JsonResponse({"id": id})


def service_request_accept(request, id):
    pass


def service_request_reject(request, id):
    pass


def service_request_cancel(request, id):
    pass


def service_request_history(request, id):
    return JsonResponse([], safe=False)


def quotes(request, id):
    if request.method == "GET":
        return JsonResponse([], safe=False)


def quote_detail(request, id):
    return JsonResponse({"id": id})


def quote_accept(request, id):
    pass


def quote_reject(request, id):
    pass


# --- Bookings and reviews ---
def bookings(request):
    return JsonResponse([], safe=False)


def booking_detail(request, id):
    return JsonResponse({"id": id})


def booking_assignments(request, id):
    pass


def booking_cancel(request, id):
    pass


def booking_complete(request, id):
    pass


def service_request_review(request, id):
    pass


# --- Notifications ---
def notifications(request):
    # TODO: filter by ?unread=true once notifications exist.
    return JsonResponse([], safe=False)


def notification_read(request, id):
    return JsonResponse({"id": id, "read": True})


def notifications_read_all(request):
    return JsonResponse({"updated": 0})
