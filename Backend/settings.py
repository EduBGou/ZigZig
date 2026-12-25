import os
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {
        "login": "5/min",
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "ZigZig API",
    "DESCRIPTION": (
        "Request-driven service marketplace API. Clients publish service requests, "
        "providers discover them and submit bids, and accepted bids become bookings."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SORT_OPERATIONS": False,
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "persistAuthorization": True,
        "displayOperationId": False,
    },
    "REDOC_DIST": "https://cdn.jsdelivr.net/npm/redoc@2.5.4",
    "TAGS": [
        {
            "name": "Authentication",
            "description": "Registration, login and token management.",
        },
        {"name": "Users", "description": "Current-user profile."},
        {"name": "Providers", "description": "Provider profiles and administrators."},
        {"name": "Marketplace", "description": "Request discovery for providers."},
        {
            "name": "Service requests",
            "description": "Client request creation and management.",
        },
        {
            "name": "Bids",
            "description": "Provider bids, reviews, acceptance and rejection.",
        },
        {
            "name": "Notifications",
            "description": (
                "In-app notification inbox, device registration, user push "
                "preferences and match alert settings."
            ),
        },
    ],
    "ENUM_NAME_OVERRIDES": {
        "ServiceRequestStatusEnum": "api.models.ServiceRequest.Status",
        "ServiceRequestKindEnum": "api.models.ServiceRequest.Kind",
        "BidStatusEnum": "api.models.Bid.Status",
        "BidSideEnum": "api.models.Bid.Side",
        "BookingStatusEnum": "api.models.Booking.Status",
        "BookingKindEnum": "api.models.Booking.Kind",
        "BookingPartyEnum": "api.models.Booking.Party",
        "PaymentStatusEnum": "api.models.Payment.Status",
        "ScheduleProposalStatusEnum": "api.models.ScheduleProposal.Status",
        "NotificationTypeEnum": "api.models.Notification.Type",
        "ProviderTypeEnum": "api.models.Provider.Type",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

AUTH_USER_MODEL = "api.User"

# Configurable booking lifecycle timings (hours unless stated otherwise).
BOOKING_PAYMENT_TIMEOUT_HOURS = int(
    os.getenv("BOOKING_PAYMENT_TIMEOUT_HOURS", "24")
)
LATE_CANCELLATION_WINDOW_HOURS = int(
    os.getenv("LATE_CANCELLATION_WINDOW_HOURS", "24")
)
LATE_CANCELLATION_RETENTION_PERCENT = os.getenv(
    "LATE_CANCELLATION_RETENTION_PERCENT", "10"
)
CONFIRMATION_WINDOW_HOURS = int(
    os.getenv("CONFIRMATION_WINDOW_HOURS", "48")
)
VISIT_CONFIRMATION_WINDOW_HOURS = int(
    os.getenv("VISIT_CONFIRMATION_WINDOW_HOURS", "48")
)
SERVICE_CONFIRMATION_WINDOW_HOURS = int(
    os.getenv("SERVICE_CONFIRMATION_WINDOW_HOURS", "48")
)


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.getenv("DJANGO_DEBUG", "False") == "True"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.getenv("DB_HOST", "localhost"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
    }
}
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "corsheaders",
    "api",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "Backend.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "Backend.wsgi.application"


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "static/"

# Media files (user uploads)
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL", "ZigZig <noreply@zigzig.local>"
)

_email_backend = os.getenv("EMAIL_BACKEND", "").strip()
_email_host = os.getenv("EMAIL_HOST", "").strip()
if not _email_backend:
    if _email_host or not DEBUG:
        _email_backend = "django.core.mail.backends.smtp.EmailBackend"
    else:
        _email_backend = "django.core.mail.backends.console.EmailBackend"

_mailer_options = {}
if _email_backend == "django.core.mail.backends.smtp.EmailBackend":
    _mailer_options = {
        "host": _email_host or "localhost",
        "port": int(os.getenv("EMAIL_PORT", "587")),
        "username": os.getenv("EMAIL_HOST_USER", ""),
        "password": os.getenv("EMAIL_HOST_PASSWORD", ""),
        "use_tls": _env_bool("EMAIL_USE_TLS", True),
        "use_ssl": _env_bool("EMAIL_USE_SSL", False),
    }
    if os.getenv("EMAIL_TIMEOUT"):
        _mailer_options["timeout"] = int(os.getenv("EMAIL_TIMEOUT"))

MAILERS = {
    "default": {
        "BACKEND": _email_backend,
        "OPTIONS": _mailer_options,
    },
}
