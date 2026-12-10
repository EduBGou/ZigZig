import json

from django.http import HttpRequest, JsonResponse
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()


def _tokens_for(user):
    token = RefreshToken.for_user(user)
    return {"refresh": str(token), "access": str(token.access_token)}


# --- Auth and users ---
@api_view(["POST"])
@permission_classes([AllowAny])
def register(request: HttpRequest):
    email = (request.data.get("email") or "").strip().lower()
    password = request.data.get("password") or ""
    name = (request.data.get("name") or "").strip()

    if not email or not password:
        return Response({"detail": "email and password are required."}, status=400)
    if User.objects.filter(email=email).exists():
        return Response({"detail": "email already registered."}, status=409)

    try:
        validate_password(password)
    except ValidationError as e:
        return Response({"detail": e.messages}, status=400)

    user = User.objects.create_user(email=email, password=password, name=name)
    return Response(
        {"user": {"id": user.id, "email": user.email}, **_tokens_for(user)},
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


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response({"id": request.user.id, "email": request.user.email})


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
