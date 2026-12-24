"""
ZigZig data model (v2 - request-driven marketplace with payments and service assurance).

Source of truth: section 9 of the product context document.
Business rules are referenced as BR## in comments. Rules that span several rows
(atomic bid acceptance, payout release, matching, address privacy) belong in the
service/view layer; the model layer only enforces what the database can enforce.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Avg, F, Q
from django.utils import timezone


def default_request_expiry():
    """Requests are open for 30 days unless the Client chooses another date."""

    return timezone.now() + timedelta(days=30)


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #

class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("The email must be set")
        if not extra_fields.get("username"):
            raise ValueError("The username must be set")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    # Django stores the password hash in the built-in `password` field.
    # Email is the login field; username is the public handle (CONTEXT.md, section 9).
    username = models.CharField(
        max_length=150,
        unique=True,
        validators=[UnicodeUsernameValidator()],
    )
    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=30, blank=True)
    profile_picture = models.ImageField(upload_to="profile_pictures/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username", "name"]

    def __str__(self):
        return self.email


# --------------------------------------------------------------------------- #
# Catalog
# --------------------------------------------------------------------------- #

class Service(models.Model):
    """Platform-defined type of service. Classifies requests and drives matching."""

    class Category(models.TextChoices):
        HOME_CARE = "home_care", "Home care"
        CLEANING_ORGANIZATION = "cleaning_organization", "Cleaning and organization"
        BUILDING = "building", "Building"
        INSTALLATION_MAINTENANCE = "installation_maintenance", "Installation and maintenance"
        BACKYARD_OUTDOOR = "backyard_outdoor", "Backyard and outdoor"
        MOVING = "moving", "Moving"

    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=40, choices=Category.choices)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #

class Provider(models.Model):
    """
    Individual professional or company that bids on requests.
    Staff, teams and schedules are managed outside ZigZig and are not modeled.
    """

    class Type(models.TextChoices):
        INDIVIDUAL = "individual", "Individual"
        COMPANY = "company", "Company"

    name = models.CharField(max_length=150)
    type = models.CharField(max_length=20, choices=Type.choices)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def review_count(self):
        return self.reviews.count()

    @property
    def average_rating(self):
        average = self.reviews.aggregate(average=Avg("rating"))["average"]
        return round(average, 2) if average is not None else None


class ProviderAdmin(models.Model):
    """Users who manage the provider, bid for it and receive its alerts."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="provider_admin_roles")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="admins")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "provider"], name="uniq_provider_admin_user_provider"),
        ]

    def __str__(self):
        return f"{self.user} -> {self.provider}"


class ProviderSpecialty(models.Model):
    """Catalog service a provider declares it can perform. Drives matching (BR01)."""

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="specialties")
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="provider_specialties")

    class Meta:
        verbose_name_plural = "provider specialties"
        constraints = [
            models.UniqueConstraint(fields=["provider", "service"], name="uniq_provider_specialty"),
        ]

    def __str__(self):
        return f"{self.provider} - {self.service}"


class ProviderServiceArea(models.Model):
    """City and state where a provider takes jobs. Drives matching (BR01)."""

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="service_areas")
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "city", "state"], name="uniq_provider_service_area"),
        ]
        indexes = [
            models.Index(fields=["state", "city"], name="idx_area_state_city"),
        ]

    def __str__(self):
        return f"{self.provider} - {self.city}/{self.state}"


class NotificationPreference(models.Model):
    """Per-user notification channel settings."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference",
    )
    push_enabled = models.BooleanField(default=True)
    timezone = models.CharField(max_length=64, default="UTC")

    def __str__(self):
        return f"Notification preferences for {self.user}"


class MatchAlertPreference(models.Model):
    """Alert settings for match notifications (BR02, BR05)."""

    class Frequency(models.TextChoices):
        INSTANT = "instant", "Instant"
        DAILY = "daily", "Daily digest"
        WEEKLY = "weekly", "Weekly digest"

    provider = models.OneToOneField(
        Provider,
        on_delete=models.CASCADE,
        related_name="match_alert_preference",
    )
    is_active = models.BooleanField(default=True)
    frequency = models.CharField(
        max_length=20,
        choices=Frequency.choices,
        default=Frequency.INSTANT,
    )
    min_budget = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    keywords = models.JSONField(default=list, blank=True)  # list of strings

    def __str__(self):
        return f"Match alerts for {self.provider}"


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #

class ServiceRequest(models.Model):
    """General request model behind PublicService and Visit proxy models.

    A PublicService is the Client's published proposal and is visible in the
    marketplace. A Visit is a private proposal originated by a Provider from a
    PublicService; it always belongs to that PublicService's Client and to the
    proposing Provider. Exact address is exposed only after award (BR15).
    """

    class Kind(models.TextChoices):
        PUBLIC_SERVICE = "public_service", "Public service"
        VISIT = "visit", "Visit"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        AWARDED = "awarded", "Awarded"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.PUBLIC_SERVICE,
        db_index=True,
    )
    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="service_requests")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="service_requests")
    # Visit fields: origin_request is the source PublicService and provider is
    # the Provider that proposed (and later executes) the Visit.
    origin_request = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="visits",
    )
    provider = models.ForeignKey(
        Provider,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="visits",
    )
    estimated_service_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    service_value_note = models.TextField(blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)

    # Public location (marketplace view)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    neighborhood = models.CharField(max_length=100, blank=True)

    # Private location (owner and awarded provider only)
    postal_code = models.CharField(max_length=10, blank=True)
    address_line = models.CharField(max_length=255)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    budget_min = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    budget_max = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    # Incremented whenever requirements change after publication. Bids record the
    # version they were submitted against so an outdated bid cannot be accepted
    # without the Provider explicitly reviewing the new requirements (BR9/BR15).
    version = models.PositiveIntegerField(default=1)

    expires_at = models.DateTimeField(default=default_request_expiry)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(budget_min__isnull=True) | Q(budget_max__isnull=True) | Q(budget_max__gte=F("budget_min")),
                name="request_budget_max_gte_min",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "service"], name="idx_request_status_service"),
            models.Index(fields=["state", "city"], name="idx_request_state_city"),
            models.Index(fields=["expires_at"], name="idx_request_expires_at"),
        ]

    def __str__(self):
        return self.title

    @property
    def can_receive_bids(self):
        return self.status == self.Status.OPEN and self.expires_at > timezone.now()

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def requirements_version(self):
        return self.version

    @property
    def is_visit(self):
        return self.kind == self.Kind.VISIT

    @property
    def is_public_service(self):
        return self.kind == self.Kind.PUBLIC_SERVICE


class PublicServiceManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(kind=ServiceRequest.Kind.PUBLIC_SERVICE)


class VisitManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(kind=ServiceRequest.Kind.VISIT)


class PublicService(ServiceRequest):
    """Proxy for the Client's public marketplace request."""

    objects = PublicServiceManager()

    class Meta:
        proxy = True

    def save(self, *args, **kwargs):
        self.kind = ServiceRequest.Kind.PUBLIC_SERVICE
        return super().save(*args, **kwargs)


class Visit(ServiceRequest):
    """Proxy for a private Visit proposed by one Provider from a PublicService."""

    objects = VisitManager()

    class Meta:
        proxy = True

    def save(self, *args, **kwargs):
        self.kind = ServiceRequest.Kind.VISIT
        return super().save(*args, **kwargs)


class RequestAttachment(models.Model):
    """Photos and documents attached to a request."""

    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="request_attachments/")
    caption = models.CharField(max_length=200, blank=True)


class RequestStatusHistory(models.Model):
    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="status_history")
    previous_status = models.CharField(max_length=20, choices=ServiceRequest.Status.choices, blank=True)
    new_status = models.CharField(max_length=20, choices=ServiceRequest.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-changed_at"]
        verbose_name_plural = "request status history"


# --------------------------------------------------------------------------- #
# Bids and messages
# --------------------------------------------------------------------------- #

class Bid(models.Model):
    """
    A Provider's proposal for a service request. Every counterproposal creates a new
    immutable version and marks the previous one `superseded` (BR9). Nothing here
    reserves a calendar slot (BR10).
    """

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        REQUIRES_REVIEW = "requires_review", "Requires provider review"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"
        EXPIRED = "expired", "Expired"
        SUPERSEDED = "superseded", "Superseded"
        CANCELLED = "cancelled", "Cancelled"

    class Side(models.TextChoices):
        PROVIDER = "provider", "Provider"
        CLIENT = "client", "Client"

    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="bids")
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, related_name="bids")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="authored_bids",
    )
    side = models.CharField(
        max_length=10,
        choices=Side.choices,
        default=Side.PROVIDER,
        db_index=True,
    )
    version = models.PositiveIntegerField(default=1)
    # Request version this bid was submitted against. When the Client edits the
    # request, older bids must be reviewed/revalidated before acceptance.
    request_version = models.PositiveIntegerField(default=1)
    requires_review = models.BooleanField(default=False)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
    )
    conditions = models.TextField(blank=True)
    warranty_days = models.PositiveIntegerField(null=True, blank=True)
    warranty_terms = models.TextField(blank=True)  # explicit "no warranty" statement when applicable (BR24)
    estimated_duration = models.DurationField(null=True, blank=True)
    message = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["service_request", "provider", "version"], name="uniq_bid_request_provider_version"
            ),
            # BR9: at most one active bid per (request, provider). A bid awaiting
            # Provider review is still active and cannot be duplicated.
            models.UniqueConstraint(
                fields=["service_request", "provider"],
                condition=Q(status__in=["submitted", "requires_review"]),
                name="uniq_active_bid_per_request_provider",
            ),
        ]
        indexes = [
            models.Index(fields=["service_request", "status"], name="idx_bid_request_status"),
        ]

    def __str__(self):
        return f"Bid {self.pk} by {self.provider} (v{self.version})"

    @property
    def needs_review(self):
        return self.requires_review

    @property
    def review_required(self):
        return self.requires_review

    @property
    def requires_provider_review(self):
        return self.requires_review

    @property
    def request_revision(self):
        return self.request_version

    @property
    def warranty_expires_at(self):
        # Warranty only starts when the Client confirms completion of a booking.
        return None

    @property
    def has_active_warranty(self):
        return bool(self.warranty_days and self.warranty_days > 0)


class Message(models.Model):
    """Thread identified by (service_request, provider): Client <-> one bidding provider."""

    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="messages")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sent_messages")
    body = models.TextField()
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sent_at"]
        indexes = [
            models.Index(fields=["service_request", "provider", "sent_at"], name="idx_message_thread"),
        ]


# --------------------------------------------------------------------------- #
# Matching and notifications
# --------------------------------------------------------------------------- #

class RequestMatch(models.Model):
    """
    Request fits a provider's specialties, areas and alert filters (BR01-BR02).
    At most one per (request, provider) (BR04); created by the idempotent matching job.
    """

    service_request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="matches")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="matches")
    matched_at = models.DateTimeField(auto_now_add=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    viewed_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-matched_at"]
        constraints = [
            models.UniqueConstraint(fields=["service_request", "provider"], name="uniq_match_request_provider"),
        ]
        indexes = [
            models.Index(fields=["provider", "dismissed_at"], name="idx_match_provider_dismissed"),
        ]


class Notification(models.Model):
    """In-app notification inbox entry."""

    class Type(models.TextChoices):
        REQUEST_MATCHED = "request_matched", "Request matched"
        BID_RECEIVED = "bid_received", "Bid received"
        BID_ACCEPTED = "bid_accepted", "Bid accepted"
        BID_REJECTED = "bid_rejected", "Bid rejected"
        BID_NEEDS_REVIEW = "bid_needs_review", "Bid needs review"
        BOOKING_MARKED_COMPLETE = "booking_marked_complete", "Booking marked complete"
        BOOKING_COMPLETION_CONFIRMED = "booking_completion_confirmed", "Booking completion confirmed"
        WARRANTY_CLAIM_OPENED = "warranty_claim_opened", "Warranty claim opened"
        WARRANTY_CLAIM_RESPONDED = "warranty_claim_responded", "Warranty claim responded"
        WARRANTY_CLAIM_RESOLVED = "warranty_claim_resolved", "Warranty claim resolved"
        WARRANTY_CLAIM_REJECTED = "warranty_claim_rejected", "Warranty claim rejected"
        VISIT_PROPOSED = "visit_proposed", "Visit proposed"
        VISIT_ACCEPTED = "visit_accepted", "Visit accepted"
        BID_COUNTERED = "bid_countered", "Bid countered"
        BOOKING_PAID = "booking_paid", "Booking paid"
        BOOKING_CANCELLED = "booking_cancelled", "Booking cancelled"
        BOOKING_REFUNDED = "booking_refunded", "Booking refunded"
        BOOKING_AWAITING_CONFIRMATION = "booking_awaiting_confirmation", "Booking awaiting confirmation"
        SCHEDULE_PROPOSED = "schedule_proposed", "Schedule proposed"
        SCHEDULE_ACCEPTED = "schedule_accepted", "Schedule accepted"
        SCHEDULE_REJECTED = "schedule_rejected", "Schedule rejected"
        SYSTEM = "system", "System"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    type = models.CharField(max_length=50, choices=Type.choices)
    title = models.CharField(max_length=200)
    body = models.TextField()
    data = models.JSONField(default=dict, blank=True)
    dedup_key = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "dedup_key"],
                name="uniq_notification_recipient_dedup",
            ),
        ]
        indexes = [
            models.Index(
                fields=["recipient", "read_at"],
                name="idx_notification_unread",
            ),
        ]


class NotificationDelivery(models.Model):
    """Queued external delivery for a notification."""

    class Channel(models.TextChoices):
        PUSH = "push", "Push"
        EMAIL = "email", "Email"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CLAIMED = "claimed", "Claimed"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        IGNORED = "ignored", "Ignored"

    notification = models.ForeignKey(
        Notification,
        on_delete=models.CASCADE,
        related_name="deliveries",
    )
    channel = models.CharField(
        max_length=20,
        choices=Channel.choices,
        default=Channel.PUSH,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempts = models.PositiveIntegerField(default=0)
    scheduled_for = models.DateTimeField(default=timezone.now, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["scheduled_for", "id"]


class Device(models.Model):
    """A user's registered push-notification device."""

    class IdType(models.TextChoices):
        FID = "fid", "Firebase installation id"
        TOKEN = "token", "Device token"

    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="devices",
    )
    registration_id = models.CharField(max_length=255, unique=True)
    id_type = models.CharField(max_length=10, choices=IdType.choices, default=IdType.FID)
    platform = models.CharField(max_length=10, choices=Platform.choices)
    last_seen_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.platform} device for {self.user}"


# --------------------------------------------------------------------------- #
# Bookings, payments, warranty and feedback
# --------------------------------------------------------------------------- #

class Booking(models.Model):
    """
    Created only by accepting a Bid (BR11). Records the agreement and blocks no
    calendar (BR10, BR17). The lifecycle is payment -> scheduling -> confirmation.
    """

    class Kind(models.TextChoices):
        VISIT = "visit", "Visit"
        EXECUTION = "execution", "Execution"

    class Status(models.TextChoices):
        AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
        AWAITING_SCHEDULE = "awaiting_schedule", "Awaiting schedule"
        SCHEDULED = "scheduled", "Scheduled"
        AWAITING_CONFIRMATION = "awaiting_confirmation", "Awaiting confirmation"
        COMPLETED = "completed", "Completed"
        REFUNDED = "refunded", "Refunded"
        CANCELLED = "cancelled", "Cancelled"

    class Party(models.TextChoices):
        CLIENT = "client", "Client"
        PROVIDER = "provider", "Provider"
        SYSTEM = "system", "System"

    service_request = models.ForeignKey(ServiceRequest, on_delete=models.PROTECT, related_name="bookings")
    bid = models.ForeignKey(Bid, on_delete=models.PROTECT, related_name="bookings")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.EXECUTION)
    start_datetime = models.DateTimeField(null=True, blank=True)
    end_datetime = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.AWAITING_PAYMENT,
        db_index=True,
    )
    cancelled_by = models.CharField(max_length=10, choices=Party.choices, blank=True, default="")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    warranty_days = models.PositiveIntegerField(null=True, blank=True)
    warranty_terms = models.TextField(blank=True)  # copied from the accepted bid (BR24)
    warranty_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["bid", "kind"], name="uniq_booking_bid_kind"),
            models.CheckConstraint(
                condition=Q(start_datetime__isnull=True)
                | Q(end_datetime__isnull=True)
                | Q(end_datetime__gt=F("start_datetime")),
                name="booking_end_after_start",
            ),
        ]

    def __str__(self):
        return f"Booking {self.pk} ({self.kind})"

    @property
    def has_active_warranty(self):
        return (
            bool(self.warranty_days and self.warranty_days > 0)
            and self.warranty_expires_at is not None
            and self.warranty_expires_at > timezone.now()
        )

    @property
    def is_terminal(self):
        return self.status in (self.Status.COMPLETED, self.Status.REFUNDED, self.Status.CANCELLED)


class Payment(models.Model):
    """
    Client's upfront payment held by ZigZig and later released to the Provider or
    refunded/partially refunded according to the booking lifecycle.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        HELD = "held", "Held"
        RELEASED = "released", "Released"
        PARTIALLY_REFUNDED = "partially_refunded", "Partially refunded"
        REFUNDED = "refunded", "Refunded"
        CANCELLED = "cancelled", "Cancelled"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="payments")
    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments_made")
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, related_name="payments_received")
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment_provider_reference = models.CharField(max_length=255, blank=True)
    refunded_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )
    provider_payout_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Payment {self.pk} ({self.status})"

    @property
    def retained_amount(self):
        return self.provider_payout_amount


class ScheduleProposal(models.Model):
    """A proposed start date/time for a Booking. Only the opposite party may respond."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        SUPERSEDED = "superseded", "Superseded"
        EXPIRED = "expired", "Expired"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="schedule_proposals")
    proposed_start = models.DateTimeField()
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="schedule_proposals",
    )
    side = models.CharField(max_length=10, choices=Bid.Side.choices)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["booking", "status"], name="idx_schedule_booking_status"),
        ]

    def __str__(self):
        return f"ScheduleProposal {self.pk} for booking {self.booking_id}"

    @property
    def proposed_end(self):
        duration = self.booking.bid.estimated_duration
        if duration is None or duration <= timedelta(0):
            duration = timedelta(hours=1)
        return self.proposed_start + duration


class WarrantyClaim(models.Model):
    """Claim against the warranty terms recorded on the booking (BR25)."""

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        RESOLVED = "resolved", "Resolved"
        REJECTED = "rejected", "Rejected"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="warranty_claims")
    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="warranty_claims")
    description = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED)
    provider_response = models.TextField(blank=True)
    resolution = models.TextField(blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]


class WarrantyClaimAttachment(models.Model):
    """Evidence attached to a warranty claim."""

    warranty_claim = models.ForeignKey(WarrantyClaim, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="warranty_claims/")
    caption = models.CharField(max_length=200, blank=True)


class Review(models.Model):
    """One review per completed request; the Client rates the Provider."""

    client = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews")
    service_request = models.OneToOneField(ServiceRequest, on_delete=models.CASCADE, related_name="review")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    is_edited = models.BooleanField(default=False)
    updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1, rating__lte=5),
                name="review_rating_between_1_and_5",
            ),
        ]

    def __str__(self):
        return f"Review {self.pk} ({self.rating}/5)"

    @property
    def edited(self):
        return self.is_edited

    @property
    def modified(self):
        return self.is_edited

    @property
    def is_modified(self):
        return self.is_edited

    @property
    def edited_at(self):
        return self.updated_at

    @property
    def last_edited_at(self):
        return self.updated_at

    @property
    def modified_at(self):
        return self.updated_at

    @property
    def review_history(self):
        return self.history.all()


class ReviewHistory(models.Model):
    """Audit trail of review creation, edits and deletions."""

    class Action(models.TextChoices):
        CREATED = "created", "Created"
        UPDATED = "updated", "Updated"
        DELETED = "deleted", "Deleted"

    review = models.ForeignKey(
        Review,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="history",
    )
    service_request = models.ForeignKey(
        ServiceRequest, on_delete=models.CASCADE, related_name="review_history"
    )
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="review_history")
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_history",
    )
    action = models.CharField(max_length=20, choices=Action.choices, default=Action.CREATED)
    rating = models.PositiveSmallIntegerField()
    comment = models.TextField(blank=True)
    previous_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    previous_comment = models.TextField(blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-changed_at"]
        verbose_name_plural = "review history"

    def __str__(self):
        return f"{self.action} review {self.review_id or 'deleted'}"


ReviewHistoryEntry = ReviewHistory