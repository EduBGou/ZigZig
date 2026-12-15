"""Authentication and current-user views."""

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from .. import serializers
from .stub_views import _not_implemented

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
