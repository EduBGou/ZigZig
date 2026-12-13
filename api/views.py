from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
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


def providers(request):
    return JsonResponse([], safe=False)


def provider_reviews(request, id):
    return JsonResponse([], safe=False)


# --- v2 domain stubs (not implemented yet) ---
def _not_implemented(request, **kwargs):
    return JsonResponse({"detail": "not implemented."}, status=501)


def provider_detail(request, id):
    return _not_implemented(request)


def provider_admins(request, id):
    return _not_implemented(request)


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
