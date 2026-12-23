"""API views package.

View modules are grouped by domain. Public view callables are re-exported here
so URL routing can continue to reference ``api.views.<name>``.
"""

from .auth_views import login, logout, me, refresh, register
from .bid_views import (
    bid_accept,
    bid_detail,
    bid_quotes,
    bid_reject,
    bid_review,
    bid_revise,
    bid_withdraw,
    bids,
    quote_accept,
    quote_reject,
)
from .booking_views import (
    booking_cancel,
    booking_confirm_completion,
    booking_detail,
    booking_mark_complete,
    booking_report_issue,
    bookings,
)
from .catalog_views import categories, service_detail, services
from .marketplace_views import marketplace_request_detail, marketplace_requests
from .notification_views import (
    device_detail,
    devices,
    notification_read,
    notifications,
    notifications_read_all,
    notifications_unread_count,
    provider_match_alert_preferences,
    provider_notification_preferences,
    user_notification_preferences,
)
from .provider_views import (
    ProviderAdminsView,
    ProviderDetailView,
    ProviderListCreateView,
    ProviderServiceAreasView,
    ProviderSpecialtiesView,
    provider_service_areas,
    provider_specialties,
)
from .review_views import (
    provider_reviews,
    review_detail,
    review_history,
    service_request_review,
    service_request_review_history,
)
from .service_request_views import (
    service_request_bids,
    service_request_cancel,
    service_request_detail,
    service_request_history,
    service_requests,
)
from .stub_views import (
    booking_payments,
    match_dismiss,
    matches,
    payment_detail,
    service_request_messages,
)
from .warranty_views import (
    booking_warranty_claims,
    warranty_claim_detail,
    warranty_claim_respond,
    warranty_claim_resolve,
)

__all__ = [
    "ProviderAdminsView",
    "ProviderDetailView",
    "ProviderListCreateView",
    "ProviderServiceAreasView",
    "ProviderSpecialtiesView",
    "bid_accept",
    "bid_detail",
    "bid_quotes",
    "bid_reject",
    "bid_review",
    "bid_revise",
    "bid_withdraw",
    "bids",
    "booking_cancel",
    "booking_confirm_completion",
    "booking_detail",
    "booking_mark_complete",
    "booking_payments",
    "booking_report_issue",
    "booking_warranty_claims",
    "bookings",
    "categories",
    "device_detail",
    "devices",
    "login",
    "logout",
    "match_dismiss",
    "matches",
    "marketplace_request_detail",
    "marketplace_requests",
    "me",
    "notification_read",
    "notifications",
    "notifications_read_all",
    "notifications_unread_count",
    "payment_detail",
    "provider_match_alert_preferences",
    "provider_notification_preferences",
    "provider_reviews",
    "provider_service_areas",
    "provider_specialties",
    "quote_accept",
    "quote_reject",
    "refresh",
    "register",
    "review_detail",
    "review_history",
    "service_detail",
    "service_request_bids",
    "service_request_cancel",
    "service_request_detail",
    "service_request_history",
    "service_request_messages",
    "service_request_review",
    "service_request_review_history",
    "service_requests",
    "services",
    "user_notification_preferences",
    "warranty_claim_detail",
    "warranty_claim_respond",
    "warranty_claim_resolve",
]
