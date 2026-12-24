from django.urls import path

from . import views

urlpatterns = [
    # --- Auth and users ---
    path('auth/register', views.register, name='register'),
    path('auth/login', views.login, name='login'),
    path('auth/refresh', views.refresh, name='refresh'),
    path('auth/logout', views.logout, name='logout'),
    path('users/me', views.me, name='me'),

    # --- Catalog (public) ---
    path('categories', views.categories, name='categories'),
    path('services', views.services, name='services'),
    path('services/<int:id>', views.service_detail, name='service-detail'),
    path('providers', views.ProviderListCreateView.as_view(), name='providers'),
    path('providers/<int:id>', views.ProviderDetailView.as_view(), name='provider-detail'),
    path('providers/<int:id>/reviews', views.provider_reviews, name='provider-reviews'),

    # --- Provider setup and alerts ---
    path('providers/<int:id>/admins', views.ProviderAdminsView.as_view(), name='provider-admins'),
    path('providers/<int:id>/specialties', views.provider_specialties, name='provider-specialties'),
    path('providers/<int:id>/service-areas', views.provider_service_areas, name='provider-service-areas'),
    path(
        'providers/<int:id>/notification-preferences',
        views.provider_notification_preferences,
        name='provider-notification-preferences',
    ),

    # --- Provider marketplace and matches ---
    path('marketplace/requests', views.marketplace_requests, name='marketplace-requests'),
    path('marketplace/requests/<int:id>', views.marketplace_request_detail, name='marketplace-request-detail'),
    path('matches', views.matches, name='matches'),
    path('matches/<int:id>/dismiss', views.match_dismiss, name='match-dismiss'),

    # --- Visits ---
    path('visits', views.visits, name='visits'),
    path('visits/<int:id>', views.visit_detail, name='visit-detail'),
    path('visits/<int:id>/cancel', views.visit_cancel, name='visit-cancel'),
    path('visits/<int:id>/history', views.visit_history, name='visit-history'),
    path('visits/<int:id>/bids', views.visit_bids, name='visit-bids'),
    path('visits/<int:id>/review', views.service_request_review, name='visit-review'),
    path(
        'visits/<int:id>/review/history',
        views.service_request_review_history,
        name='visit-review-history',
    ),

    # --- Service requests ---
    path('service-requests', views.service_requests, name='service-requests'),
    path('service-requests/<int:id>', views.service_request_detail, name='service-request-detail'),
    path('service-requests/<int:id>/cancel', views.service_request_cancel, name='service-request-cancel'),
    path('service-requests/<int:id>/history', views.service_request_history, name='service-request-history'),
    path('service-requests/<int:id>/bids', views.service_request_bids, name='service-request-bids'),
    path(
        'service-requests/<int:id>/visits',
        views.service_request_visits,
        name='service-request-visits',
    ),
    path('service-requests/<int:id>/messages', views.service_request_messages, name='service-request-messages'),
    path('service-requests/<int:id>/review', views.service_request_review, name='service-request-review'),
    path(
        'service-requests/<int:id>/review/history',
        views.service_request_review_history,
        name='service-request-review-history',
    ),

    # --- Reviews ---
    path('reviews/<int:id>', views.review_detail, name='review-detail'),
    path('reviews/<int:id>/history', views.review_history, name='review-history'),

    # --- Bids ---
    path('bids', views.bids, name='bids'),
    path('bids/<int:id>', views.bid_detail, name='bid-detail'),
    path('bids/<int:id>/revise', views.bid_revise, name='bid-revise'),
    path('bids/<int:id>/counter', views.bid_counter, name='bid-counter'),
    path('bids/<int:id>/review', views.bid_review, name='bid-review'),
    path('bids/<int:id>/revalidate', views.bid_review, name='bid-revalidate'),
    path('bids/<int:id>/withdraw', views.bid_withdraw, name='bid-withdraw'),
    path('bids/<int:id>/accept', views.bid_accept, name='bid-accept'),
    path('bids/<int:id>/reject', views.bid_reject, name='bid-reject'),

    # --- Bookings, payments and warranties ---
    path('bookings', views.bookings, name='bookings'),
    path('bookings/<int:id>', views.booking_detail, name='booking-detail'),
    path('bookings/<int:id>/cancel', views.booking_cancel, name='booking-cancel'),
    path('bookings/<int:id>/pay', views.booking_pay, name='booking-pay'),
    path(
        'bookings/<int:id>/schedule-proposals',
        views.booking_schedule_proposals,
        name='booking-schedule-proposals',
    ),
    path(
        'bookings/<int:id>/schedule',
        views.booking_schedule_proposals,
        name='booking-schedule',
    ),
    path(
        'bookings/<int:id>/mark-complete',
        views.booking_mark_complete,
        name='booking-mark-complete',
    ),
    path(
        'bookings/<int:id>/confirm-completion',
        views.booking_confirm_completion,
        name='booking-confirm-completion',
    ),
    path('bookings/<int:id>/report-issue', views.booking_report_issue, name='booking-report-issue'),
    path('bookings/<int:id>/payments', views.booking_payments, name='booking-payments'),
    path(
        'schedule-proposals/<int:id>',
        views.schedule_proposal_detail,
        name='schedule-proposal-detail',
    ),
    path(
        'schedule-proposals/<int:id>/accept',
        views.schedule_proposal_accept,
        name='schedule-proposal-accept',
    ),
    path(
        'schedule-proposals/<int:id>/reject',
        views.schedule_proposal_reject,
        name='schedule-proposal-reject',
    ),
    path('payments/<int:id>', views.payment_detail, name='payment-detail'),
    path(
        'bookings/<int:id>/warranty-claims',
        views.booking_warranty_claims,
        name='booking-warranty-claims',
    ),
    path('warranty-claims/<int:id>', views.warranty_claim_detail, name='warranty-claim-detail'),
    path('warranty-claims/<int:id>/respond', views.warranty_claim_respond, name='warranty-claim-respond'),
    path('warranty-claims/<int:id>/resolve', views.warranty_claim_resolve, name='warranty-claim-resolve'),

    # --- Notifications ---
    path('devices', views.devices, name='devices'),
    path('devices/<int:id>', views.device_detail, name='device-detail'),
    path(
        'users/me/notification-preferences',
        views.user_notification_preferences,
        name='user-notification-preferences',
    ),
    path(
        'providers/<int:id>/match-alert-preferences',
        views.provider_match_alert_preferences,
        name='match-alert-preferences',
    ),
    path('notifications', views.notifications, name='notifications'),
    path(
        'notifications/unread-count',
        views.notifications_unread_count,
        name='notifications-unread-count',
    ),
    path('notifications/read-all', views.notifications_read_all, name='notifications-read-all'),
    path('notifications/<int:id>/read', views.notification_read, name='notification-read'),
]
