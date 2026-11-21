from django.conf import settings
from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


# =============================================================================
# Users
# =============================================================================


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("The email must be set")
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
    # password_hash -> Django stores the hash in the built-in `password` field
    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=30, blank=True)
    profile_picture = models.ImageField(upload_to="profile_pictures/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["name"]

    def __str__(self):
        return self.email


# =============================================================================
# Providers, professionals and teams
# =============================================================================


class Provider(models.Model):
    class Type(models.TextChoices):
        INDIVIDUAL = "individual", "Individual"
        COMPANY = "company", "Company"

    name = models.CharField(max_length=255)
    type = models.CharField(max_length=20, choices=Type.choices)

    def __str__(self):
        return self.name


class ProviderAdmin(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="provider_admins")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="admins")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "provider"], name="unique_provider_admin"),
        ]

    def __str__(self):
        return f"{self.user} admin of {self.provider}"


class Professional(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="professional")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)

    def __str__(self):
        return str(self.user)


class EmploymentRelationship(models.Model):
    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="employments"
    )
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="employments")
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.professional} @ {self.provider}"


class WorkingSchedule(models.Model):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    professional = models.ForeignKey(
        Professional, on_delete=models.CASCADE, related_name="working_schedules"
    )
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()

    def __str__(self):
        return f"{self.professional} - {self.get_weekday_display()}"


class Team(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    name = models.CharField(max_length=255)
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="teams")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)

    def __str__(self):
        return self.name


class ExecutorUnit(models.Model):
    class Type(models.TextChoices):
        INDIVIDUAL = "individual", "Individual"
        TEAM = "team", "Team"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="executor_units")
    type = models.CharField(max_length=20, choices=Type.choices)
    team = models.ForeignKey(
        Team, on_delete=models.SET_NULL, null=True, blank=True, related_name="executor_units"
    )
    priority = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)

    def __str__(self):
        return f"{self.provider} - {self.type} #{self.pk}"


# =============================================================================
# Catalog
# =============================================================================


class Service(models.Model):
    class Category(models.TextChoices):
        HOME_CARE = "home_care", "Home Care"
        CLEANING_ORGANIZATION = "cleaning_organization", "Cleaning and Organization"
        BUILDING = "building", "Building"
        INSTALLATION_MAINTENANCE = "installation_maintenance", "Installation and Maintenance"
        BACKYARD_OUTDOOR = "backyard_outdoor", "Backyard and Outdoor"
        MOVING = "moving", "Moving"

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=40, choices=Category.choices)

    def __str__(self):
        return self.name


class PricingModel(models.TextChoices):
    HOURLY = "hourly", "Hourly"
    BUDGET = "budget", "Budget"
    FIXED = "fixed", "Fixed"


class ProviderService(models.Model):
    class AcceptanceMode(models.TextChoices):
        AUTOMATIC = "automatic", "Automatic"
        MANUAL = "manual", "Manual"

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="provider_services")
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="provider_services")
    pricing_model = models.CharField(max_length=20, choices=PricingModel.choices)
    acceptance_mode = models.CharField(max_length=20, choices=AcceptanceMode.choices)
    min_notice = models.PositiveIntegerField(help_text="Minimum notice, in minutes.")
    max_booking_horizon = models.PositiveIntegerField(
        help_text="How far ahead a booking can be made, in days."
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "service"], name="unique_provider_service"),
        ]

    def __str__(self):
        return f"{self.provider} - {self.service}"


class ServiceExecutorUnit(models.Model):
    provider_service = models.ForeignKey(
        ProviderService, on_delete=models.CASCADE, related_name="service_executor_units"
    )
    executor_unit = models.ForeignKey(
        ExecutorUnit, on_delete=models.CASCADE, related_name="service_executor_units"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider_service", "executor_unit"], name="unique_service_executor_unit"
            ),
        ]

    def __str__(self):
        return f"{self.provider_service} / {self.executor_unit}"


# =============================================================================
# Pricing
# =============================================================================


class PricingConfiguration(models.Model):
    provider_service = models.OneToOneField(
        ProviderService, on_delete=models.CASCADE, related_name="pricing_configuration"
    )
    pricing_model = models.CharField(max_length=20, choices=PricingModel.choices)

    def __str__(self):
        return f"{self.provider_service} ({self.pricing_model})"


class HourlyPricing(models.Model):
    pricing_configuration = models.OneToOneField(
        PricingConfiguration, on_delete=models.CASCADE, related_name="hourly_pricing"
    )
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2)
    min_hours = models.PositiveIntegerField(default=1)
    max_hours = models.PositiveIntegerField(null=True, blank=True)
    buffer_time = models.PositiveIntegerField(default=0, help_text="In minutes.")

    def __str__(self):
        return f"Hourly {self.hourly_rate}"


class BudgetPricing(models.Model):
    pricing_configuration = models.OneToOneField(
        PricingConfiguration, on_delete=models.CASCADE, related_name="budget_pricing"
    )
    visit_fee = models.DecimalField(max_digits=10, decimal_places=2)
    deductible_visit_fee = models.BooleanField(
        default=False, help_text="Visit fee is deducted from the final price if the quote is accepted."
    )
    visit_duration = models.PositiveIntegerField(help_text="In minutes.")

    def __str__(self):
        return f"Budget visit fee {self.visit_fee}"


class FixedPricing(models.Model):
    pricing_configuration = models.OneToOneField(
        PricingConfiguration, on_delete=models.CASCADE, related_name="fixed_pricing"
    )
    price = models.DecimalField(max_digits=10, decimal_places=2)
    duration = models.PositiveIntegerField(help_text="In minutes.")
    buffer_time = models.PositiveIntegerField(default=0, help_text="In minutes.")
    conditions = models.TextField(blank=True)

    def __str__(self):
        return f"Fixed {self.price}"


# =============================================================================
# Requests, quotes and bookings
# =============================================================================


class ServiceRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        QUOTED = "quoted", "Quoted"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
        COMPLETED = "completed", "Completed"

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="service_requests"
    )
    provider_service = models.ForeignKey(
        ProviderService, on_delete=models.PROTECT, related_name="service_requests"
    )
    description = models.TextField(blank=True)
    requested_start_datetime = models.DateTimeField()
    requested_end_datetime = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Request #{self.pk} ({self.status})"


class Quote(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"

    service_request = models.ForeignKey(
        ServiceRequest, on_delete=models.CASCADE, related_name="quotes"
    )
    version = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    duration = models.PositiveIntegerField(help_text="In minutes.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["service_request", "version"], name="unique_quote_version"
            ),
        ]

    def __str__(self):
        return f"Quote v{self.version} for request #{self.service_request_id}"


class QuoteItem(models.Model):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="items")
    description = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        return f"{self.quantity} x {self.description}"


class Booking(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name="bookings")
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)

    def __str__(self):
        return f"Booking #{self.pk} ({self.status})"


class BookingAssignment(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="assignments")
    executor_unit = models.ForeignKey(
        ExecutorUnit, on_delete=models.PROTECT, related_name="booking_assignments"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "executor_unit"], name="unique_booking_assignment"
            ),
        ]

    def __str__(self):
        return f"{self.booking} -> {self.executor_unit}"


class RequestStatusHistory(models.Model):
    service_request = models.ForeignKey(
        ServiceRequest, on_delete=models.CASCADE, related_name="status_history"
    )
    previous_status = models.CharField(
        max_length=20, choices=ServiceRequest.Status.choices, blank=True
    )
    new_status = models.CharField(max_length=20, choices=ServiceRequest.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="request_status_changes",
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-changed_at"]
        verbose_name_plural = "request status history"

    def __str__(self):
        return f"#{self.service_request_id}: {self.previous_status} -> {self.new_status}"


# =============================================================================
# Feedback and notifications
# =============================================================================


class Review(models.Model):
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews"
    )
    service_request = models.OneToOneField(
        ServiceRequest, on_delete=models.CASCADE, related_name="review"
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Review {self.rating}/5 for request #{self.service_request_id}"


class Notification(models.Model):
    class Type(models.TextChoices):
        REQUEST = "request", "Request"
        QUOTE = "quote", "Quote"
        BOOKING = "booking", "Booking"
        REVIEW = "review", "Review"
        SYSTEM = "system", "System"

    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    title = models.CharField(max_length=255)
    message = models.TextField()
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.SYSTEM)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title