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
    path('providers', views.providers, name='providers'),
    path('providers/<int:id>', views.provider_detail, name='provider-detail'),
    path('providers/<int:id>/services', views.provider_services, name='provider-services'),
    path('providers/<int:id>/reviews', views.provider_reviews, name='provider-reviews'),
    path(
        'provider-services/<int:id>',
        views.provider_service_detail,
        name='provider-service-detail',
    ),
    path(
        'provider-services/<int:id>/availability',
        views.availability,
        name='availability',
    ),

    # --- Provider management ---
    path('providers/<int:id>/admins', views.provider_admins, name='provider-admins'),
    path(
        'providers/<int:id>/professionals',
        views.provider_professionals,
        name='provider-professionals',
    ),
    path(
        'professionals/<int:id>/schedule',
        views.professional_schedule,
        name='professional-schedule',
    ),
    path('providers/<int:id>/teams', views.provider_teams, name='provider-teams'),
    path(
        'providers/<int:id>/executor-units',
        views.provider_executor_units,
        name='provider-executor-units',
    ),
    path(
        'provider-services/<int:id>/pricing',
        views.provider_service_pricing,
        name='provider-service-pricing',
    ),
    path(
        'provider-services/<int:id>/executor-units',
        views.provider_service_executor_units,
        name='provider-service-executor-units',
    ),

    # --- Requests, quotes and history ---
    path('service-requests', views.service_requests, name='service-requests'),
    path(
        'service-requests/<int:id>',
        views.service_request_detail,
        name='service-request-detail',
    ),
    path(
        'service-requests/<int:id>/accept',
        views.service_request_accept,
        name='service-request-accept',
    ),
    path(
        'service-requests/<int:id>/reject',
        views.service_request_reject,
        name='service-request-reject',
    ),
    path(
        'service-requests/<int:id>/cancel',
        views.service_request_cancel,
        name='service-request-cancel',
    ),
    path(
        'service-requests/<int:id>/history',
        views.service_request_history,
        name='service-request-history',
    ),
    path(
        'service-requests/<int:id>/quotes',
        views.quotes,
        name='quotes',
    ),
    path('quotes/<int:id>', views.quote_detail, name='quote-detail'),
    path('quotes/<int:id>/accept', views.quote_accept, name='quote-accept'),
    path('quotes/<int:id>/reject', views.quote_reject, name='quote-reject'),

    # --- Bookings and reviews ---
    path('bookings', views.bookings, name='bookings'),
    path('bookings/<int:id>', views.booking_detail, name='booking-detail'),
    path(
        'bookings/<int:id>/assignments',
        views.booking_assignments,
        name='booking-assignments',
    ),
    path('bookings/<int:id>/cancel', views.booking_cancel, name='booking-cancel'),
    path('bookings/<int:id>/complete', views.booking_complete, name='booking-complete'),
    path(
        'service-requests/<int:id>/review',
        views.service_request_review,
        name='service-request-review',
    ),

    # --- Notifications ---
    path('notifications', views.notifications, name='notifications'),
    path(
        'notifications/read-all',
        views.notifications_read_all,
        name='notifications-read-all',
    ),
    path(
        'notifications/<int:id>/read',
        views.notification_read,
        name='notification-read',
    ),
]
