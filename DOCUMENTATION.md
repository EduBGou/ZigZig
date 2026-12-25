# ZigZig — Technical Documentation

**Purpose:** Technical overview of the ZigZig backend, including architecture, configuration, data model, API conventions, development workflow and implementation status.

## 1. Overview

ZigZig is a request-driven service marketplace connecting Clients and Providers through PublicServices, private Visits, versioned two-sided Bid negotiation, held Payments, bilateral scheduling and confirmation-based payouts.

The backend is built with Django and Django REST Framework (DRF), exposing a REST API under `/api/v1/`.

The system uses PostgreSQL for persistence and JWT authentication through SimpleJWT.

The backend covers:

- User authentication and provider management.
- PublicServices (proxy of `ServiceRequest`) and provider discovery.
- Private Visits originated by Providers from PublicServices.
- Versioned Bids with two-sided negotiation and request-edit review.
- Matching and notifications.
- Bookings, held payments, simulated payment processing, schedule proposals, cancellation/refund rules and deadline processing.
- Confirmation windows, reviews and warranty claims.

Refer to `CONTEXT.md` for product requirements, domain definitions and business rules.

## 2. Architecture

| Component | Responsibility |
|---|---|
| `Backend/` | Django configuration, settings, timing configuration and root URL routing. |
| `api/` | Domain models, serializers, views, permissions, migrations and API routes. |
| `api/views/` | Domain view modules: auth, catalog, providers, marketplace, service requests, Visits, bids, bookings/payments/scheduling, reviews, warranties, notifications and placeholders. |
| `api/services/` | Service-layer domain operations shared by views and management commands: `bookings.py`, `service_requests.py`, `matching.py`, `notifications.py`. |
| `api/management/commands/` | Periodic and maintenance commands: `process_booking_deadlines`, `close_expired_requests`, `process_notifications`, `send_match_digests`, `send_match_summaries`. |
| PostgreSQL | Primary relational database. |
| Django REST Framework | API development, serialization and permissions. |
| drf-spectacular | OpenAPI 3 schema generation, Swagger UI and ReDoc. |
| SimpleJWT | Access and refresh token authentication. |
| Docker Compose | Local database infrastructure. |

### Request flow

HTTP request → URL routing → DRF views → serializers, permissions and services → Django ORM → PostgreSQL.

Domain operations involving state transitions (Bid acceptance/negotiation, Visit proposal, payment, scheduling, cancellation, confirmation, refunds and Visit cascades) use `transaction.atomic()` and row locks (`select_for_update(of=("self",))` where joined relations are used). Invalid state transitions return HTTP `409 Conflict`.

## 3. Configuration and Authentication

Configuration is managed through environment variables, loaded from `.env` using `python-dotenv`.

Main configuration variables:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Django cryptographic secret. |
| `DJANGO_DEBUG` | Debug mode. |
| `DJANGO_ALLOWED_HOSTS` | Allowed application hosts. |
| `POSTGRES_DB` | Database name. |
| `POSTGRES_USER` | Database user. |
| `POSTGRES_PASSWORD` | Database password. |
| `POSTGRES_PORT` | Database port. |
| `DB_HOST` | Database hostname. |
| `BOOKING_PAYMENT_TIMEOUT_HOURS` | Hours before an unpaid Booking is cancelled (default `24`). |
| `LATE_CANCELLATION_WINDOW_HOURS` | Hours before the agreed start that define a late Client cancellation (default `24`). |
| `LATE_CANCELLATION_RETENTION_PERCENT` | Percentage retained for the Provider on a late Client cancellation (default `10`). |
| `CONFIRMATION_WINDOW_HOURS` | Fallback confirmation window duration in hours (default `48`). |
| `VISIT_CONFIRMATION_WINDOW_HOURS` | Confirmation window for Visit Bookings (default `48`). |
| `SERVICE_CONFIRMATION_WINDOW_HOURS` | Confirmation window for execution/service Bookings (default `48`). |
| `EMAIL_BACKEND` | Optional explicit Django email backend override. When empty, SMTP is used if `EMAIL_HOST` is set (or outside development), otherwise the console backend. |
| `EMAIL_HOST` / `EMAIL_PORT` | SMTP host and port (`587` by default). Leave `EMAIL_HOST` empty in development for the console backend. |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | SMTP credentials. |
| `EMAIL_USE_TLS` / `EMAIL_USE_SSL` | SMTP transport security flags (`EMAIL_USE_TLS=True` by default; the two are mutually exclusive). |
| `EMAIL_TIMEOUT` | Optional SMTP timeout in seconds. |
| `DEFAULT_FROM_EMAIL` | Sender address for transactional emails (default `ZigZig <noreply@zigzig.local>`). |

Authentication uses a custom `User` model (`api.User`).

- Email is the login credential.
- Username is a unique public identifier.
- Access tokens expire after 15 minutes.
- Refresh tokens expire after 7 days.
- Refresh-token rotation and blacklist support are enabled.
- Protected endpoints use JWT authentication.

## 4. Data Model

All domain models are defined in `api/models.py`.

| Domain | Main models |
|---|---|
| Users and providers | `User`, `Provider`, `ProviderAdmin` |
| Provider configuration | `ProviderSpecialty`, `ProviderServiceArea`, `MatchAlertPreference` (with `min_budget`) |
| Service catalog | `Service` |
| Requests | `ServiceRequest` plus proxies `PublicService` (`kind=public_service`) and `Visit` (`kind=visit`), `RequestAttachment`, `RequestStatusHistory` |
| Marketplace and negotiation | `RequestMatch`, `Bid`, `Message` |
| Notifications | `Notification`, `NotificationDelivery`, `Device`, `NotificationPreference` |
| Agreements and scheduling | `Booking`, `ScheduleProposal` |
| Financial operations | `Payment` |
| Service assurance | `WarrantyClaim`, `WarrantyClaimAttachment`, `Review`, `ReviewHistory` |

### `ServiceRequest` proxies

- `ServiceRequest` holds shared request fields and `kind`.
- `PublicService` manager filters `kind=public_service`; `PublicService.save()` forces the kind.
- `Visit` manager filters `kind=visit`; `Visit.save()` forces the kind. Visits have `origin_request` (source PublicService), `provider`, `estimated_service_value` and `service_value_note`. They are private and excluded from marketplace, search and matching.
- Requests have no time-window fields, no `flexible_schedule` and no related `RequestTimeWindow` model.

### `Bid`

- Fields include `service_request`, `provider`, `author`, `side` (`client`/`provider`), `version`, `request_version`, `requires_review`, `reviewed_at`, `price`, `conditions`, `warranty_days`, `warranty_terms`, `estimated_duration`, `message`, `status`, `expires_at`, timestamps.
- Statuses: `submitted`, `requires_review`, `accepted`, `rejected`, `withdrawn`, `expired`, `superseded`, `cancelled`.
- Every counterproposal/revision creates a new row; the previous version becomes `superseded` and is immutable. Only the opposite party may respond to the latest version (Provider revision after request edits remains allowed for review).
- No `pricing_model`, `visit_fee`, `deductible_visit_fee`, `proposed_start` or `proposed_end`.

### `Booking`

- Created only by accepting a Bid, with kind `visit` or `execution`.
- Statuses: `awaiting_payment`, `awaiting_schedule`, `scheduled`, `awaiting_confirmation`, `completed`, `refunded`, `cancelled`.
- `cancelled_by` is one of `client`, `provider`, `system`.
- `start_datetime`/`end_datetime` remain null until a ScheduleProposal is accepted; end derives from the accepted Bid's `estimated_duration` (1-hour fallback for legacy bids without duration).
- Warranty fields (`warranty_days`, `warranty_terms`, `warranty_expires_at`) are stored on the Booking; warranty expiry starts when completion is confirmed.

### `Payment`

- One Payment per Booking created at Bid acceptance.
- Statuses: `pending`, `held`, `released`, `partially_refunded`, `refunded`, `cancelled`.
- Tracks `amount`, `payment_provider_reference` (simulated gateway reference), `refunded_amount`, `provider_payout_amount` (alias `retained_amount`), `paid_at`, `released_at`.

### `ScheduleProposal`

- Fields: `booking`, `proposed_start`, `proposed_by`, `side`, `status`, `responded_at`, `created_at`.
- Statuses: `pending`, `accepted`, `rejected`, `superseded`, `expired`.
- `proposed_end` is derived from the accepted Bid's `estimated_duration`.
- Only `proposed_start` is accepted from clients. Proposals are valid only for future times and, when a schedule exists, before the current agreed start.

### Constraints and invariants

- Unique usernames and provider administration relationships.
- Unique provider specialties and service areas.
- One match per request/provider pair.
- One active bid per request/provider pair and unique versions per request/provider.
- One Booking per `(bid, kind)`.
- Booking `end_datetime` must be after `start_datetime` when both are present.
- Requests track `version`; Bids record `request_version` and `requires_review` so stale Bids cannot be accepted without Provider revalidation.
- Referential integrity between requests, Bids, Bookings, Payments, ScheduleProposals, warranties and reviews.

The schema is defined by migrations `0001`–`0007`; `0006` removes legacy Quote/Budget structures and `0007` introduces the realigned core flow (`PublicService`/`Visit` proxies, Bid negotiation fields, Booking/Payment lifecycle fields and `ScheduleProposal`). Existing migrations are not edited after creation.

## 5. API Reference

Base path: `/api/v1/`

Routes are defined without trailing slashes.

OpenAPI documentation:

- `GET /api/schema` — OpenAPI 3.0.3 schema (YAML; use `Accept: application/json` for JSON).
- `/api/docs` (also `/swagger`) — Swagger UI with JWT bearer authorization.
- `/api/redoc` — ReDoc reference.

### Key route groups

- **Auth/users:** `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/users/me`.
- **Catalog/providers:** `/categories`, `/services`, `/services/{id}`, `/providers`, `/providers/{id}`, `/providers/{id}/reviews`, `/providers/{id}/admins`, `/providers/{id}/specialties`, `/providers/{id}/service-areas`, `/providers/{id}/match-alert-preferences`, `/providers/{id}/notification-preferences` (placeholder).
- **Marketplace:** `/marketplace/requests`, `/marketplace/requests/{id}` (searches only PublicServices; exact address hidden unless owner or awarded Provider).
- **Service requests (PublicServices):** `GET/POST /service-requests`, `GET/PATCH/PUT/DELETE /service-requests/{id}`, `POST /service-requests/{id}/cancel`, `GET /service-requests/{id}/history`, `GET/POST /service-requests/{id}/bids`, `GET/POST /service-requests/{id}/visits`, `/service-requests/{id}/messages` (placeholder), `/service-requests/{id}/review`, `/service-requests/{id}/review/history`.
- **Visits:** `GET/POST /visits` (POST accepts `origin_request` or `service_request` to propose a Visit), `GET /visits/{id}`, `POST/DELETE /visits/{id}/cancel`, `GET /visits/{id}/history`, `GET/POST /visits/{id}/bids` (GET lists bids; POST intentionally returns `409` because Visits are created with their Bid), `/visits/{id}/review`, `/visits/{id}/review/history`.
- **Bids:** `POST /bids`, `GET/PATCH/DELETE /bids/{id}`, `POST /bids/{id}/revise`, `POST /bids/{id}/counter`, `POST /bids/{id}/review` (alias `/revalidate`), `POST /bids/{id}/withdraw`, `POST /bids/{id}/accept`, `POST /bids/{id}/reject`.
- **Bookings/payments/scheduling:** `GET /bookings`, `GET /bookings/{id}`, `POST /bookings/{id}/cancel`, `POST /bookings/{id}/pay`, `GET /bookings/{id}/payments`, `GET /payments/{id}`, `GET/POST /bookings/{id}/schedule-proposals` (alias `/bookings/{id}/schedule`), `GET /schedule-proposals/{id}`, `POST /schedule-proposals/{id}/accept`, `POST /schedule-proposals/{id}/reject`, `POST /bookings/{id}/report-issue`, `POST /bookings/{id}/confirm-completion`, `POST /bookings/{id}/mark-complete` (deprecated compatibility endpoint).
- **Warranty claims:** `/bookings/{id}/warranty-claims`, `/warranty-claims/{id}`, `/warranty-claims/{id}/respond`, `/warranty-claims/{id}/resolve`.
- **Reviews:** `/reviews/{id}`, `/reviews/{id}/history`.
- **Notifications/devices:** `/devices`, `/devices/{id}`, `/users/me/notification-preferences`, `/notifications`, `/notifications/unread-count`, `/notifications/read-all`, `/notifications/{id}/read`.

### Behavior highlights

- **Visit proposal:** Provider Admins only. Requires an open PublicService, no active service Bid by that Provider and no existing pending Visit for that Provider. Atomically creates a Visit with `kind=visit`, `provider`, `origin_request`, copies location fields and creates a version-1 visit Bid (`side=provider`, `author=provider admin`) using the informed value. Optional `estimated_service_value` and `service_value_note` are stored on the Visit.
- **Visit acceptance:** A Visit Bid is accepted by the Client. The Visit becomes `awarded`; a Visit Booking (`kind=visit`) and pending Payment are created; the exact address unlocks for that Provider. The source PublicService and its other Bids are untouched.
- **Service Bid acceptance:** Awards the PublicService, rejects other active service Bids, creates an `execution` Booking and pending Payment, and cancels other Providers' unfinished Visits (`open`/`awarded`) linked to the PublicService. Paid Visit Bookings are refunded using the late-cancellation rule (10% retained to the Visit Provider if within 24h; full refund otherwise). If a Visit's confirmation window is already open, it follows normal confirmation/refund flow instead.
- **Bid negotiation:** `PATCH /bids/{id}` with revision/counter fields or `POST /bids/{id}/counter` creates a new immutable version. The opposite side may accept/reject/counter; same-side actions return `409`.
- **Payment:** `POST /bookings/{id}/pay` (Client only) simulates a successful payment, moves Payment to `held` and Booking to `awaiting_schedule`. Unpaid Bookings are cancelled after the configured timeout, with Booking `cancelled_by=system`, Payment `cancelled` and PublicService reopened if not expired.
- **Scheduling:** `POST /bookings/{id}/schedule-proposals` accepts only `proposed_start`. Requires a paid Booking (`awaiting_schedule` or `scheduled`), a future start, and a start before the current agreed start when scheduled. Only the opposite party may accept/reject. Acceptance sets Booking `start_datetime`/`end_datetime` and `scheduled`; older pending proposals are superseded and pending proposals expire when their proposed time arrives.
- **Cancellation:** `POST /bookings/{id}/cancel` or `POST/DELETE /visits/{id}/cancel` (Visit cancellation delegates to Booking cancellation for awarded Visits). Rules as in `CONTEXT.md`: Client advance/no-schedule/Provider cancellation → full refund; Client late (<24h before current agreed start) → 90% refund / 10% retained to Provider (configurable); after start or confirmation window open → `409`. Provider cancellation or refund reopens PublicService when not expired; Client cancellation sets PublicService `cancelled` and cascades Visits. Address access is revoked.
- **Confirmation:** `POST /bookings/{id}/confirm-completion` (Client only, inside confirmation window) releases held Payment to Provider (`released`), marks Booking and request/Visit `completed`, starts warranty. `POST /bookings/{id}/report-issue` (Client only, inside window) refunds in full and marks Booking `refunded` (PublicService reopens; Visit cancelled). Timeout past window close refunds automatically.
- **Deadlines:** `process_booking_deadlines` expires pending ScheduleProposals, cancels unpaid Bookings after the payment timeout, opens confirmation windows (`scheduled` → `awaiting_confirmation`) and refunds timed-out `awaiting_confirmation` Bookings. Booking views also lazily refresh deadlines on access.
- **Reviews:** Allowed only after a Booking reaches `completed` or `refunded` (or the request itself is `completed`). Denied with `409` for cancelled/expired requests and unfilled requests.

### Status sets

- **ServiceRequest/Visit:** `open`, `awarded`, `completed`, `cancelled`, `expired`.
- **ServiceRequest/Visit kind:** `public_service`, `visit`.
- **Bid:** `submitted`, `requires_review`, `accepted`, `rejected`, `withdrawn`, `expired`, `superseded`, `cancelled`.
- **Bid side:** `client`, `provider`.
- **Booking kind:** `visit`, `execution`.
- **Booking:** `awaiting_payment`, `awaiting_schedule`, `scheduled`, `awaiting_confirmation`, `completed`, `refunded`, `cancelled`.
- **Payment:** `pending`, `held`, `released`, `partially_refunded`, `refunded`, `cancelled`.
- **ScheduleProposal:** `pending`, `accepted`, `rejected`, `superseded`, `expired`.

## 6. Implementation Status

| Feature | Status |
|---|---|
| Registration and authentication | Implemented |
| JWT refresh and logout | Implemented |
| Current-user endpoint | Implemented (`GET`; `PATCH` pending) |
| Provider registration, profile CRUD and administrator management | Implemented |
| Service requests / PublicServices (create, edit, cancel, expiration, history, attachments) | Implemented |
| Private Visits (propose, list, detail, cancel, history, visibility rules) | Implemented |
| Marketplace discovery with address privacy | Implemented (PublicServices only) |
| Bids (submit, two-sided counter/revise, review, withdraw, accept, reject) | Implemented |
| Bookings, payments (simulated gateway), scheduling, cancellation/refunds, confirmation | Implemented |
| Schedule proposals and booking deadline processing | Implemented |
| Provider specialties and service areas | Implemented |
| Notification preferences | Implemented |
| Matching and notifications | Implemented (in-app inbox, FCM + transactional email delivery queue, daily/weekly digest commands) |
| Warranty claims | Implemented |
| Reviews and review history | Implemented |
| Messaging and a few placeholders (`/matches`, messages, provider notification preferences) | Pending / placeholder `501` |
| Quotes and Budget pricing model | Removed |
| Time windows | Removed |

Requests auto-close on expiration when accessed or via `manage.py close_expired_requests`; expiring a PublicService cancels its unfinished Visits and expires active Bids. Run `manage.py process_booking_deadlines` periodically (scheduled) to advance booking deadlines; booking reads also refresh deadlines lazily.

Notification events create an in-app `Notification` and queued `NotificationDelivery` rows in the same database transaction; HTTP requests never call FCM or send email. Run `python manage.py process_notifications` (scheduled) to claim pending deliveries and dispatch by channel: push messages go through FCM, while transactional emails are rendered from the text and HTML templates in `api/templates/emails/` and sent with `django.core.mail`. Transient failures for either channel are retried with backoff up to the delivery attempt limit. Run `python manage.py send_match_summaries` (or `send_match_digests`) for daily/weekly match digests. FCM credentials are read from `FCM_CREDENTIALS_FILE` (or standard Google application credentials) when processing deliveries.

Transactional emails are sent for critical money/commitment events only: service or Visit `bid_accepted` to the Client and Provider Admins (a Visit acceptance still sends only one email per recipient), `booking_paid`, `schedule_accepted` (first schedule and reschedules), `booking_awaiting_confirmation` (Client only), `booking_completion_confirmed`, `booking_cancelled`, `booking_refunded`, `warranty_claim_opened` (Provider Admins), and `warranty_claim_resolved` / `warranty_claim_rejected` (Client and Provider Admins). Email deliveries ignore push preferences and have no opt-out. Emails never include exact addresses or payment amounts; they contain only the event summary and safe reference IDs.

Automated tests live in `api/tests/`, grouped by domain entity with shared fixtures in `api/tests/common.py`. `test_realigned_core_flow.py` covers the realigned flow end-to-end: model removals/proxies, Visit proposal/restrictions/visibility, Visit acceptance independence, Visit cascades and refund retention, two-sided negotiation, payment/held funds/timeout, schedule proposal rules/expiry, cancellation/refund matrix, confirmation windows/denial/timeout and review eligibility.

## 7. Development Workflow

### Database and migrations

```powershell
docker compose up -d db

.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
```

Check for uncommitted model changes:

```powershell
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

### Run the application

```powershell
.\.venv\Scripts\python.exe manage.py runserver
```

### Run tests

```powershell
.\.venv\Scripts\python.exe manage.py test api -v 2
```

Validate the OpenAPI schema:

```powershell
.\.venv\Scripts\python.exe manage.py spectacular --validate
```

### Database lifecycle

```powershell
docker compose down
docker compose down -v
```

The second command deletes the PostgreSQL data volume and should only be used when a database reset is intended.

## 8. CI/CD

GitHub Actions workflows are maintained in `.github/workflows/`.

- **CI:** Runs Django checks, migration validation, automated tests and Docker image builds.
- **CD:** Builds and publishes production images to GitHub Container Registry (GHCR) when a version tag is pushed or a manual deployment is triggered.
- **Dependabot:** Checks dependencies and proposes updates.

Production images are built using the repository's `Dockerfile`.

## 9. Security and Production Considerations

Before production deployment, ensure:

- `DJANGO_DEBUG=False`.
- A secure `DJANGO_SECRET_KEY` and database credentials.
- Proper `DJANGO_ALLOWED_HOSTS` configuration.
- HTTPS and appropriate security settings.
- Explicit CORS origins.
- Configured media storage for uploaded files.
- JWT authentication and permissions on every protected endpoint.
- Dedicated serializers for public and private request representations.
- Restrict or disable `/api/schema`, `/api/docs` and `/api/redoc` in production if they should not be public.

**Critical privacy requirement:** The Client's exact address must never be exposed through marketplace responses, notifications, unaccepted bids or pending Visits. It is revealed only after Bid acceptance to the awarded Provider (including the Visit Provider for a Visit) and is revoked on cancellation or refund.

**Critical consistency requirement:** Bid acceptance, Visit proposal, negotiation, payment, scheduling, cancellation, refunds and confirmation must use database transactions and row locks to prevent double awards or inconsistent payment states.

**No external push or email calls during HTTP requests:** Notification creation is transactional and both push and email deliveries are queued for background processing. Transactional emails never include exact addresses or payment amounts, and SMTP failures are isolated to the delivery worker with retry/backoff.
