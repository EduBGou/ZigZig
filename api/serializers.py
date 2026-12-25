from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import (
    Bid,
    Booking,
    Device,
    MatchAlertPreference,
    Notification,
    NotificationDelivery,
    NotificationPreference,
    Payment,
    Provider,
    ProviderAdmin,
    ProviderServiceArea,
    ProviderSpecialty,
    RequestAttachment,
    RequestStatusHistory,
    Review,
    ReviewHistory,
    ScheduleProposal,
    Service,
    ServiceRequest,
    WarrantyClaim,
    WarrantyClaimAttachment,
)

User = get_user_model()


class ProviderAdminUserSerializer(serializers.ModelSerializer):
    """Public representation of a provider admin (no email)."""

    class Meta:
        model = User
        fields = ["id", "username", "name"]


class ProviderAdminSerializer(serializers.ModelSerializer):
    user = ProviderAdminUserSerializer(read_only=True)

    class Meta:
        model = ProviderAdmin
        fields = ["id", "user"]


class ProviderSpecialtySerializer(serializers.ModelSerializer):
    """A catalog service declared by a provider."""

    service_id = serializers.IntegerField(source="service.id", read_only=True)
    service_name = serializers.CharField(source="service.name", read_only=True)
    service_category = serializers.CharField(source="service.category", read_only=True)

    class Meta:
        model = ProviderSpecialty
        fields = [
            "id",
            "service",
            "service_id",
            "service_name",
            "service_category",
        ]
        read_only_fields = fields


class ProviderServiceAreaSerializer(serializers.ModelSerializer):
    """A city/state pair where a provider accepts jobs."""

    class Meta:
        model = ProviderServiceArea
        fields = ["id", "city", "state"]
        read_only_fields = ["id"]


class ProviderSpecialtyInputSerializer(serializers.Serializer):
    """Documentation and validation helper for adding a provider specialty."""

    service_id = serializers.IntegerField(required=False)
    service = serializers.JSONField(required=False)
    service_name = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField(required=False, allow_blank=True)


class ProviderServiceAreaInputSerializer(serializers.Serializer):
    """Documentation and validation helper for adding a provider service area."""

    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    state = serializers.CharField(max_length=2, required=False, allow_blank=True)
    service_area = serializers.JSONField(required=False)
    area = serializers.JSONField(required=False)
    location = serializers.JSONField(required=False)


class ProviderSerializer(serializers.ModelSerializer):
    admins = ProviderAdminSerializer(many=True, read_only=True)
    specialties = ProviderSpecialtySerializer(many=True, read_only=True)
    service_areas = ProviderServiceAreaSerializer(many=True, read_only=True)
    average_rating = serializers.FloatField(read_only=True)
    review_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Provider
        fields = [
            "id",
            "name",
            "type",
            "description",
            "created_at",
            "admins",
            "specialties",
            "service_areas",
            "average_rating",
            "review_count",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "admins",
            "specialties",
            "service_areas",
            "average_rating",
            "review_count",
        ]
        extra_kwargs = {
            "description": {"required": True, "allow_blank": False},
        }


class ProviderAdminCreateSerializer(serializers.Serializer):
    """Resolve a user by id, email or username to add as a provider admin."""

    user_id = serializers.IntegerField(required=False)
    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)

    def validate(self, attrs):
        lookup = None
        if attrs.get("user_id") is not None:
            lookup = {"id": attrs["user_id"]}
        elif attrs.get("email"):
            lookup = {"email": attrs["email"].strip().lower()}
        elif attrs.get("username"):
            lookup = {"username__iexact": attrs["username"].strip()}

        if lookup is None:
            raise serializers.ValidationError(
                "provide user_id, email or username."
            )

        try:
            attrs["user"] = User.objects.get(**lookup)
        except User.DoesNotExist:
            raise serializers.ValidationError({"user": "user not found."})

        return attrs


class RequestAttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = RequestAttachment
        fields = ["id", "file", "caption"]
        read_only_fields = ["id"]


class ProviderSummarySerializer(serializers.ModelSerializer):
    average_rating = serializers.FloatField(read_only=True)
    review_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Provider
        fields = ["id", "name", "type", "average_rating", "review_count"]


class BidSerializer(serializers.ModelSerializer):
    """A Bid version in a negotiation thread. Never includes the private address
    unless the bid is accepted and the related booking is still active."""

    provider = ProviderSummarySerializer(read_only=True)
    provider_id = serializers.IntegerField(source="provider.id", read_only=True)
    author = ProviderAdminUserSerializer(read_only=True)
    author_id = serializers.IntegerField(read_only=True)
    needs_review = serializers.BooleanField(read_only=True)
    review_required = serializers.BooleanField(read_only=True)
    requires_provider_review = serializers.BooleanField(read_only=True)
    request_revision = serializers.IntegerField(source="request_version", read_only=True)
    warranty_expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    has_active_warranty = serializers.BooleanField(read_only=True)
    estimated_duration = serializers.DurationField(read_only=True, allow_null=True)
    is_latest = serializers.SerializerMethodField()
    is_active = serializers.SerializerMethodField()
    service_address = serializers.SerializerMethodField()
    address_line = serializers.SerializerMethodField()
    exact_address = serializers.SerializerMethodField()
    postal_code = serializers.SerializerMethodField()
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()

    class Meta:
        model = Bid
        fields = [
            "id",
            "service_request",
            "provider",
            "provider_id",
            "author",
            "author_id",
            "side",
            "version",
            "request_version",
            "request_revision",
            "requires_review",
            "needs_review",
            "review_required",
            "requires_provider_review",
            "reviewed_at",
            "price",
            "conditions",
            "warranty_days",
            "warranty_terms",
            "warranty_expires_at",
            "has_active_warranty",
            "estimated_duration",
            "message",
            "status",
            "is_latest",
            "is_active",
            "created_at",
            "expires_at",
            "service_address",
            "address_line",
            "exact_address",
            "postal_code",
            "latitude",
            "longitude",
        ]
        read_only_fields = fields

    ACTIVE_STATUSES = (Bid.Status.SUBMITTED, Bid.Status.REQUIRES_REVIEW)

    def _is_latest(self, obj):
        latest_id = (
            Bid.objects.filter(
                service_request_id=obj.service_request_id,
                provider_id=obj.provider_id,
            )
            .order_by("-version", "-id")
            .values_list("id", flat=True)
            .first()
        )
        return latest_id == obj.id

    @extend_schema_field(serializers.BooleanField())
    def get_is_latest(self, obj):
        return self._is_latest(obj)

    @extend_schema_field(serializers.BooleanField())
    def get_is_active(self, obj):
        return obj.status in self.ACTIVE_STATUSES and self._is_latest(obj)

    def _private_address(self, obj):
        if obj.status != Bid.Status.ACCEPTED:
            return None
        request = obj.service_request
        if request.status in (
            ServiceRequest.Status.CANCELLED,
            ServiceRequest.Status.EXPIRED,
        ):
            return None
        bookings = list(obj.bookings.all())
        if bookings and not any(
            booking.status
            not in (Booking.Status.CANCELLED, Booking.Status.REFUNDED)
            for booking in bookings
        ):
            return None
        return request

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_service_address(self, obj):
        service_request = self._private_address(obj)
        return service_request.address_line if service_request else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_address_line(self, obj):
        return self.get_service_address(obj)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_exact_address(self, obj):
        return self.get_service_address(obj)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_postal_code(self, obj):
        service_request = self._private_address(obj)
        return service_request.postal_code if service_request else None

    @extend_schema_field(
        serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    )
    def get_latitude(self, obj):
        service_request = self._private_address(obj)
        return service_request.latitude if service_request else None

    @extend_schema_field(
        serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    )
    def get_longitude(self, obj):
        service_request = self._private_address(obj)
        return service_request.longitude if service_request else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.status != Bid.Status.ACCEPTED:
            for field in (
                "service_address",
                "address_line",
                "exact_address",
                "postal_code",
                "latitude",
                "longitude",
            ):
                data.pop(field, None)
        return data


class ServiceRequestSerializer(serializers.ModelSerializer):
    """
    Service request representation.

    Private location fields and received bids are only emitted when the context
    explicitly allows them. Public marketplace responses must never contain the
    exact address (BR15).
    """

    client = ProviderAdminUserSerializer(read_only=True)
    service = serializers.PrimaryKeyRelatedField(queryset=Service.objects.all())
    service_id = serializers.IntegerField(source="service.id", read_only=True)
    service_name = serializers.CharField(source="service.name", read_only=True)
    service_category = serializers.CharField(source="service.category", read_only=True)
    category = serializers.CharField(source="service.category", read_only=True)
    address = serializers.CharField(source="address_line", read_only=True)
    exact_address = serializers.CharField(source="address_line", read_only=True)
    zip_code = serializers.CharField(source="postal_code", read_only=True)
    attachments = RequestAttachmentSerializer(many=True, read_only=True)
    photos = RequestAttachmentSerializer(source="attachments", many=True, read_only=True)
    bids = BidSerializer(many=True, read_only=True)
    received_bids = BidSerializer(source="bids", many=True, read_only=True)
    bid_count = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    approximate_location = serializers.SerializerMethodField()
    requirements_version = serializers.IntegerField(source="version", read_only=True)
    origin_request_id = serializers.IntegerField(source="origin_request.id", read_only=True)
    provider_id = serializers.IntegerField(source="provider.id", read_only=True)
    provider_name = serializers.CharField(source="provider.name", read_only=True)
    estimated_service_value_note = serializers.CharField(
        source="service_value_note", read_only=True
    )
    visit_bid = serializers.SerializerMethodField()

    class Meta:
        model = ServiceRequest
        fields = [
            "id",
            "kind",
            "client",
            "service",
            "service_id",
            "service_name",
            "service_category",
            "category",
            "title",
            "description",
            "status",
            "city",
            "state",
            "neighborhood",
            "postal_code",
            "zip_code",
            "address_line",
            "address",
            "exact_address",
            "latitude",
            "longitude",
            "location",
            "approximate_location",
            "budget_min",
            "budget_max",
            "version",
            "requirements_version",
            "origin_request",
            "origin_request_id",
            "provider",
            "provider_id",
            "provider_name",
            "estimated_service_value",
            "service_value_note",
            "estimated_service_value_note",
            "visit_bid",
            "expires_at",
            "created_at",
            "attachments",
            "photos",
            "bid_count",
            "bids",
            "received_bids",
        ]
        read_only_fields = [
            "id",
            "kind",
            "client",
            "status",
            "version",
            "origin_request",
            "provider",
            "estimated_service_value",
            "service_value_note",
            "created_at",
            "service_id",
            "service_name",
            "service_category",
            "category",
            "location",
            "approximate_location",
            "bid_count",
        ]
        extra_kwargs = {
            "address_line": {"required": True, "allow_blank": False},
            "city": {"required": True, "allow_blank": False},
            "state": {"required": True, "allow_blank": False},
        }

    @extend_schema_field(serializers.IntegerField())
    def get_bid_count(self, obj):
        return obj.bids.exclude(
            status__in=[
                Bid.Status.WITHDRAWN,
                Bid.Status.SUPERSEDED,
                Bid.Status.CANCELLED,
            ]
        ).count()

    @extend_schema_field(BidSerializer(allow_null=True))
    def get_visit_bid(self, obj):
        if obj.kind != ServiceRequest.Kind.VISIT:
            return None
        bid = (
            obj.bids.select_related("provider", "author", "service_request")
            .order_by("-version", "-id")
            .first()
        )
        if bid is None:
            return None
        return BidSerializer(bid, context=self.context).data

    @extend_schema_field(serializers.CharField())
    def get_location(self, obj):
        parts = [obj.neighborhood, obj.city, obj.state]
        return ", ".join(part for part in parts if part)

    @extend_schema_field(serializers.CharField())
    def get_approximate_location(self, obj):
        return self.get_location(obj)

    def validate(self, attrs):
        budget_min = attrs.get("budget_min", getattr(self.instance, "budget_min", None))
        budget_max = attrs.get("budget_max", getattr(self.instance, "budget_max", None))
        if budget_min is not None and budget_max is not None and budget_max < budget_min:
            raise serializers.ValidationError(
                {"budget_max": "budget_max must be greater than or equal to budget_min."}
            )
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("include_private", False):
            for field in (
                "postal_code",
                "zip_code",
                "address_line",
                "address",
                "exact_address",
                "latitude",
                "longitude",
            ):
                data.pop(field, None)
        if not self.context.get("include_bids", False):
            data.pop("bids", None)
            data.pop("received_bids", None)
        return data


class ServiceRequestSearchSerializer(serializers.ModelSerializer):
    """Public search result for providers. Never exposes the exact address."""

    client = ProviderAdminUserSerializer(read_only=True)
    service_id = serializers.IntegerField(source="service.id", read_only=True)
    service_name = serializers.CharField(source="service.name", read_only=True)
    service_category = serializers.CharField(source="service.category", read_only=True)
    category = serializers.CharField(source="service.category", read_only=True)
    publication_date = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = ServiceRequest
        fields = [
            "id",
            "client",
            "service",
            "service_id",
            "service_name",
            "service_category",
            "category",
            "title",
            "description",
            "status",
            "city",
            "state",
            "neighborhood",
            "budget_min",
            "budget_max",
            "created_at",
            "publication_date",
            "expires_at",
        ]
        read_only_fields = fields


class BidCreateSerializer(serializers.Serializer):
    """Validate a bid submitted for a service request."""

    provider = serializers.PrimaryKeyRelatedField(
        queryset=Provider.objects.all(), required=False
    )
    provider_id = serializers.IntegerField(required=False)
    price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    conditions = serializers.CharField(required=False, allow_blank=True, default="")
    warranty_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    warranty_terms = serializers.CharField(required=False, allow_blank=True, default="")
    estimated_duration = serializers.DurationField(required=False, allow_null=True)
    message = serializers.CharField(required=False, allow_blank=True, default="")
    expires_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate(self, attrs):
        provider = attrs.get("provider")
        provider_id = attrs.get("provider_id")
        if provider is None and provider_id is not None:
            try:
                provider = Provider.objects.get(pk=provider_id)
            except Provider.DoesNotExist:
                raise serializers.ValidationError({"provider_id": "provider not found."})
        if provider is None:
            raise serializers.ValidationError(
                {"provider_id": "provider or provider_id is required."}
            )
        attrs["provider"] = provider
        return attrs


class BidReviewSerializer(serializers.Serializer):
    """Provider confirms that a bid has been checked against updated requirements."""

    reviewed = serializers.BooleanField(required=False, default=True)
    message = serializers.CharField(required=False, allow_blank=True)
    conditions = serializers.CharField(required=False, allow_blank=True)
    warranty_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    warranty_terms = serializers.CharField(required=False, allow_blank=True)


class VisitProposalSerializer(serializers.Serializer):
    """Documentation/validation shape for a Provider proposing a Visit."""

    provider = serializers.PrimaryKeyRelatedField(
        queryset=Provider.objects.all(), required=False
    )
    provider_id = serializers.IntegerField(required=False)
    price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    conditions = serializers.CharField(required=False, allow_blank=True, default="")
    warranty_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    warranty_terms = serializers.CharField(required=False, allow_blank=True, default="")
    estimated_duration = serializers.DurationField(required=False, allow_null=True)
    message = serializers.CharField(required=False, allow_blank=True, default="")
    estimated_service_value = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True
    )
    service_value_note = serializers.CharField(required=False, allow_blank=True, default="")
    title = serializers.CharField(required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)


# --------------------------------------------------------------------------- #
# OpenAPI documentation helpers
# --------------------------------------------------------------------------- #

class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True)
    name = serializers.CharField(required=False, allow_blank=True)


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class RefreshRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class LogoutRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)


class CurrentUserSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    email = serializers.EmailField(read_only=True)
    username = serializers.CharField(read_only=True)


class RegisterResponseSerializer(TokenPairSerializer):
    user = CurrentUserSerializer(read_only=True)


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


class RequestAttachmentInputSerializer(serializers.Serializer):
    file = serializers.FileField()
    caption = serializers.CharField(required=False, allow_blank=True)


class ServiceRequestWriteSerializer(serializers.Serializer):
    """Documentation-only request shape accepted by the service request endpoints."""

    service = serializers.PrimaryKeyRelatedField(
        queryset=Service.objects.all(), required=False
    )
    service_id = serializers.IntegerField(required=False)
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False)
    city = serializers.CharField(max_length=100, required=False)
    state = serializers.CharField(max_length=2, required=False)
    neighborhood = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )
    postal_code = serializers.CharField(
        max_length=10, required=False, allow_blank=True
    )
    address_line = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    latitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, required=False, allow_null=True
    )
    longitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, required=False, allow_null=True
    )
    budget_min = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True
    )
    budget_max = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True
    )
    expires_at = serializers.DateTimeField(required=False)
    attachments = RequestAttachmentInputSerializer(many=True, required=False)


class BidRevisionSerializer(serializers.Serializer):
    """Documentation-only request shape accepted when revising a bid."""

    price = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False
    )
    conditions = serializers.CharField(required=False, allow_blank=True)
    warranty_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    warranty_terms = serializers.CharField(required=False, allow_blank=True)
    estimated_duration = serializers.DurationField(required=False, allow_null=True)
    message = serializers.CharField(required=False, allow_blank=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    reviewed = serializers.BooleanField(required=False)


class RequestStatusHistorySerializer(serializers.ModelSerializer):
    changed_by = ProviderAdminUserSerializer(read_only=True)

    class Meta:
        model = RequestStatusHistory
        fields = [
            "id",
            "previous_status",
            "new_status",
            "changed_by",
            "changed_at",
        ]


class ReviewSerializer(serializers.ModelSerializer):
    """Public representation of a client's review of a provider."""

    client = ProviderAdminUserSerializer(read_only=True)
    client_id = serializers.IntegerField(source="client.id", read_only=True)
    provider = serializers.PrimaryKeyRelatedField(read_only=True)
    provider_id = serializers.IntegerField(source="provider.id", read_only=True)
    provider_name = serializers.CharField(source="provider.name", read_only=True)
    edited_at = serializers.DateTimeField(source="updated_at", read_only=True)
    last_edited_at = serializers.DateTimeField(source="updated_at", read_only=True)
    modified_at = serializers.DateTimeField(source="updated_at", read_only=True)
    edited = serializers.BooleanField(source="is_edited", read_only=True)
    modified = serializers.BooleanField(source="is_edited", read_only=True)
    is_modified = serializers.BooleanField(source="is_edited", read_only=True)

    class Meta:
        model = Review
        fields = [
            "id",
            "client",
            "client_id",
            "service_request",
            "provider",
            "provider_id",
            "provider_name",
            "rating",
            "comment",
            "created_at",
            "updated_at",
            "edited_at",
            "last_edited_at",
            "modified_at",
            "is_edited",
            "edited",
            "modified",
            "is_modified",
        ]
        read_only_fields = fields


class ReviewWriteSerializer(serializers.Serializer):
    """Validate a review submission or edit."""

    rating = serializers.IntegerField(min_value=1, max_value=5)
    comment = serializers.CharField(
        max_length=2000,
        required=False,
        allow_blank=True,
        allow_null=True,
    )

    def validate_comment(self, value):
        return value or ""


class ReviewHistorySerializer(serializers.ModelSerializer):
    changed_by = ProviderAdminUserSerializer(read_only=True)
    client = ProviderAdminUserSerializer(read_only=True)

    class Meta:
        model = ReviewHistory
        fields = [
            "id",
            "review",
            "service_request",
            "provider",
            "client",
            "action",
            "rating",
            "comment",
            "previous_rating",
            "previous_comment",
            "changed_by",
            "changed_at",
        ]
        read_only_fields = fields


class ScheduleProposalSerializer(serializers.ModelSerializer):
    proposed_by = ProviderAdminUserSerializer(read_only=True)
    proposed_by_id = serializers.IntegerField(read_only=True)
    proposed_end = serializers.DateTimeField(read_only=True, allow_null=True)

    class Meta:
        model = ScheduleProposal
        fields = [
            "id",
            "booking",
            "proposed_start",
            "proposed_end",
            "proposed_by",
            "proposed_by_id",
            "side",
            "status",
            "created_at",
            "responded_at",
        ]
        read_only_fields = fields


class ScheduleProposalCreateSerializer(serializers.Serializer):
    proposed_start = serializers.DateTimeField()


class PaymentSerializer(serializers.ModelSerializer):
    provider_id = serializers.IntegerField(source="provider.id", read_only=True)
    client_id = serializers.IntegerField(source="client.id", read_only=True)
    retained_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True
    )

    class Meta:
        model = Payment
        fields = [
            "id",
            "booking",
            "client",
            "client_id",
            "provider",
            "provider_id",
            "amount",
            "status",
            "payment_provider_reference",
            "refunded_amount",
            "retained_amount",
            "provider_payout_amount",
            "paid_at",
            "released_at",
            "created_at",
        ]
        read_only_fields = fields


class BookingSerializer(serializers.ModelSerializer):
    warranty_expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    has_active_warranty = serializers.BooleanField(read_only=True)
    client_id = serializers.IntegerField(
        source="service_request.client_id", read_only=True
    )
    provider_id = serializers.IntegerField(source="bid.provider_id", read_only=True)
    confirmation_window_opens_at = serializers.SerializerMethodField()
    confirmation_window_closes_at = serializers.SerializerMethodField()
    confirmation_window_open = serializers.SerializerMethodField()
    payments = PaymentSerializer(many=True, read_only=True)
    pending_schedule_proposals = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            "id",
            "service_request",
            "bid",
            "client_id",
            "provider_id",
            "kind",
            "start_datetime",
            "end_datetime",
            "status",
            "cancelled_by",
            "cancelled_at",
            "confirmation_window_opens_at",
            "confirmation_window_closes_at",
            "confirmation_window_open",
            "warranty_days",
            "warranty_terms",
            "warranty_expires_at",
            "has_active_warranty",
            "payments",
            "pending_schedule_proposals",
            "created_at",
        ]
        read_only_fields = fields

    def _window(self, obj):
        from .services.bookings import confirmation_window

        return confirmation_window(obj)

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_confirmation_window_opens_at(self, obj):
        window = self._window(obj)
        return window[0] if window else None

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_confirmation_window_closes_at(self, obj):
        window = self._window(obj)
        return window[1] if window else None

    @extend_schema_field(serializers.BooleanField())
    def get_confirmation_window_open(self, obj):
        from django.utils import timezone

        if obj.status not in (
            Booking.Status.SCHEDULED,
            Booking.Status.AWAITING_CONFIRMATION,
        ):
            return False
        window = self._window(obj)
        if not window:
            return False
        now = timezone.now()
        return window[0] <= now < window[1]

    @extend_schema_field(ScheduleProposalSerializer(many=True))
    def get_pending_schedule_proposals(self, obj):
        proposals = [
            proposal
            for proposal in obj.schedule_proposals.all()
            if proposal.status == ScheduleProposal.Status.PENDING
        ]
        return ScheduleProposalSerializer(proposals, many=True).data


class WarrantyClaimAttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = WarrantyClaimAttachment
        fields = ["id", "file", "caption"]
        read_only_fields = ["id"]


class WarrantyClaimSerializer(serializers.ModelSerializer):
    attachments = WarrantyClaimAttachmentSerializer(many=True, read_only=True)
    client = ProviderAdminUserSerializer(read_only=True)
    client_id = serializers.IntegerField(source="client.id", read_only=True)
    booking_id = serializers.IntegerField(source="booking.id", read_only=True)

    class Meta:
        model = WarrantyClaim
        fields = [
            "id",
            "booking",
            "booking_id",
            "client",
            "client_id",
            "description",
            "status",
            "provider_response",
            "resolution",
            "submitted_at",
            "resolved_at",
            "attachments",
        ]
        read_only_fields = fields


class WarrantyClaimWriteSerializer(serializers.Serializer):
    description = serializers.CharField()


class WarrantyClaimRespondSerializer(serializers.Serializer):
    provider_response = serializers.CharField(allow_blank=True)


class WarrantyClaimResolveSerializer(serializers.Serializer):
    resolution = serializers.CharField(allow_blank=True, required=False)
    status = serializers.ChoiceField(
        choices=[WarrantyClaim.Status.RESOLVED, WarrantyClaim.Status.REJECTED],
        required=False,
    )
    resolved = serializers.BooleanField(required=False)
    rejected = serializers.BooleanField(required=False)


class DeviceSerializer(serializers.ModelSerializer):
    """A user's push-notification device."""

    class Meta:
        model = Device
        fields = [
            "id",
            "registration_id",
            "id_type",
            "platform",
            "last_seen_at",
        ]
        read_only_fields = ["id", "last_seen_at"]
        extra_kwargs = {
            "registration_id": {
                "required": True,
                "allow_blank": False,
                "validators": [],
            },
            "platform": {"required": True},
        }


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id",
            "recipient",
            "type",
            "title",
            "body",
            "data",
            "dedup_key",
            "read_at",
            "is_read",
            "created_at",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.BooleanField())
    def get_is_read(self, obj):
        return obj.read_at is not None


class NotificationDeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationDelivery
        fields = [
            "id",
            "notification",
            "channel",
            "status",
            "attempts",
            "scheduled_for",
            "sent_at",
            "last_error",
        ]
        read_only_fields = fields


def validate_timezone(value):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    timezone_name = str(value or "").strip()
    if not timezone_name:
        raise serializers.ValidationError("timezone must not be blank.")
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise serializers.ValidationError(f"invalid timezone: {timezone_name}.")
    return timezone_name


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    timezone = serializers.CharField(required=False)

    class Meta:
        model = NotificationPreference
        fields = ["push_enabled", "timezone"]
        read_only_fields = []

    def validate_timezone(self, value):
        return validate_timezone(value)


class MatchAlertPreferenceSerializer(serializers.ModelSerializer):
    keywords = serializers.ListField(
        child=serializers.CharField(allow_blank=False),
        required=False,
    )

    class Meta:
        model = MatchAlertPreference
        fields = [
            "is_active",
            "frequency",
            "min_budget",
            "keywords",
        ]
        read_only_fields = []


class UnreadCountSerializer(serializers.Serializer):
    unread_count = serializers.IntegerField(read_only=True)


class NotificationReadAllResultSerializer(serializers.Serializer):
    detail = serializers.CharField(read_only=True)
    updated = serializers.IntegerField(read_only=True)
