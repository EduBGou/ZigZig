# ZigZig — Project Documentation

> **AI-generated documentation:** This document was partially generated with AI assistance. It reflects the repository state at the time of writing and should be reviewed and maintained as the project evolves.

This document describes the architecture, configuration, data model, API surface, and current implementation status of the ZigZig backend. Product requirements, glossary, pricing models, and business rules BR01–BR26 live in [CONTEXT.md](CONTEXT.md).

---

## 1. Overview

ZigZig is a **request-driven service marketplace** with payments and service assurance:

- a **Client** publishes a service request (what, where, when, optional budget);
- matching providers are alerted and any provider can browse open requests;
- providers send **bids** (Fixed price or Budget only, never hourly);
- the Client accepts exactly one bid, atomically creating a **booking**;
- the Client pays through ZigZig before the service, ZigZig holds the funds, and the Provider is paid only after completion is confirmed;
- warranty terms are recorded on the booking and warranty claims are tracked in-app.

ZigZig does **not** manage professionals, teams, executor units, availability calendars or provider capacity; those are the provider's responsibility outside the app.

The backend exposes a versioned REST-style API under `/api/v1/`:

- registration and JWT authentication (the only fully working vertical slice);
- the v2 domain model (providers, specialties, service areas, alerts, requests, bids, quotes, messages, matches, notifications, bookings, payments, warranties, reviews);
- explicit status changes as `POST` actions (`accept`, `reject`, `cancel`, `withdraw`, `mark-complete`, ...);
- v2 domain endpoints are registered but return `501 Not Implemented` until built.

---

## 2. Architecture

| Component | Responsibility |
| --- | --- |
| `Backend/` | Django project package: settings, root URL configuration, WSGI/ASGI entry points |
| `api/` | Single Django app containing all domain models, routes, and views |
| PostgreSQL | Primary datastore, run through Docker Compose |
| SimpleJWT | Access/refresh tokens and refresh-token blacklist |
| DRF | API toolkit; auth/user views are DRF function views, the remaining views are plain Django functions |

### Request flow

```text
HTTP request
  → Backend/urls.py            (prefix: /api/v1/)
  → api/urls.py                (v2 route table)
  → api/views.py               (DRF function views for auth/users; plain Django stubs elsewhere)
  → api/models.py              (ORM models, v2)
  → PostgreSQL
```

### Current implementation style

The **authentication and user slice is implemented** using DRF function views
(`@api_view`) and DRF `Response` objects:

- `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, and `POST /auth/logout`
  are public (`AllowAny`).
- `GET /users/me` requires a valid JWT (`IsAuthenticated`).

The v2 domain views are plain Django functions that return
`501 {"detail": "not implemented."}`. Two catalog endpoints and two provider
catalog endpoints still return empty placeholders. There are no serializers or DRF
`APIView`/`ViewSet` classes yet.

---

## 3. Configuration

Settings live in `Backend/settings.py` and are loaded from environment variables, with
`.env` loaded via `python-dotenv`.

### Environment variables

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | Yes | — | Django cryptographic secret |
| `DJANGO_DEBUG` | No | `False` | Enables debug mode when exactly `True` |
| `POSTGRES_DB` | Yes | — | PostgreSQL database name |
| `POSTGRES_USER` | Yes | — | PostgreSQL user |
| `POSTGRES_PASSWORD` | Yes | — | PostgreSQL password |
| `POSTGRES_PORT` | No | `5432` | PostgreSQL port (also used by Compose) |
| `DB_HOST` | No | `localhost` | PostgreSQL host used by Django |
| `DJANGO_ALLOWED_HOSTS` | No | `[]` | Comma-separated hosts accepted by Django (for example `api.example.com,localhost`) |

Docker Compose also reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_PORT` from `.env`.

### Authentication settings

| Setting | Value |
| --- | --- |
| `AUTH_USER_MODEL` | `api.User` |
| Login field | `email` (`USERNAME_FIELD`) |
| Public handle | `username` (unique, `UnicodeUsernameValidator`, required at registration) |
| Default auth class | `rest_framework_simplejwt.authentication.JWTAuthentication` |
| Default permission | `rest_framework.permissions.IsAuthenticated` |
| Access token lifetime | 15 minutes |
| Refresh token lifetime | 7 days |
| Refresh rotation | Enabled |
| Blacklist after rotation | Enabled |
| `UPDATE_LAST_LOGIN` | Enabled |
| Authorization header | `Bearer <access_token>` |
| Login throttle rate | `5/min` configured via `DEFAULT_THROTTLE_RATES["login"]` |
| Token blacklist app | `rest_framework_simplejwt.token_blacklist` |

> The DRF authentication and permission defaults apply to the DRF-decorated views
> (`/auth/*` and `/users/me`). The v2 domain stubs are plain Django views and bypass
> DRF entirely. No `DEFAULT_THROTTLE_CLASSES` are configured and the `login` view does
> not declare a throttle class, so the `5/min` login rate is defined but **not enforced** yet.

### Other settings

- `ALLOWED_HOSTS` is read from `DJANGO_ALLOWED_HOSTS` (comma-separated; empty by default).
- `CorsMiddleware` is enabled, but `CORS_ALLOWED_ORIGINS` is not configured.
- Email uses the console backend (`MAILERS`).
- `MEDIA_ROOT` / `MEDIA_URL` are not configured even though `User.profile_picture`,
  `RequestAttachment.file`, and `WarrantyClaimAttachment.file` are file fields.

---

## 4. Database

- Engine: `django.db.backends.postgresql`
- Docker image: `postgres:16-alpine`
- Container: `zigzig-postgres`
- Volume: `zigzig_postgres_data`
- Health check: `pg_isready`

### Migrations

The v1 migration was replaced by a freshly generated **v2 initial migration**. The project
had no business data, so the models were rewritten and the initial migration regenerated
(CONTEXT.md, section 11).

| App | Migration | Status |
| --- | --- | --- |
| `api` | `0001_initial` (v2 schema) | Created and applied |
| `auth`, `admin`, `contenttypes`, `sessions` | Django built-ins | Applied |
| `token_blacklist` | SimpleJWT built-ins | Applied |

If `AUTH_USER_MODEL` changes after the first migration, Django reports
`InconsistentMigrationHistory`. In development with no data, reset the database and re-run
migrations.

### Rebuilding the database from scratch

```powershell
docker compose down -v          # removes the Postgres volume
docker compose up -d db
.\.venv\Scripts\python.exe manage.py migrate
```

---

## 5. Data model (v2)

All models are defined in `api/models.py`. The authoritative description is CONTEXT.md,
section 9; the table below summarizes the implemented schema.

### Users and providers

| Model | Key fields | Notes |
| --- | --- | --- |
| `User` | `username`, `email`, `name`, `phone`, `profile_picture`, `created_at`, `is_active`, `is_staff` | Custom user; email is the login field; `username` is a unique public handle (required at registration, validated with Django's username rules); inherits `PermissionsMixin`. |
| `Provider` | `name`, `type` (`individual`, `company`), `description`, `created_at` | Staff, teams and schedules are outside ZigZig. |
| `ProviderAdmin` | `user`, `provider` | Unique per pair; users who manage the provider and bid for it. |
| `ProviderSpecialty` | `provider`, `service` | Unique per pair; drives matching (BR01). |
| `ProviderServiceArea` | `provider`, `city`, `state` | Unique per triple; indexed by state/city; drives matching (BR01). |
| `NotificationPreference` | `provider` (1:1), `is_active`, `frequency`, `channel_in_app`, `channel_email`, `channel_push`, `min_budget`, `keywords` (JSON list) | Alert settings (BR02, BR05). Frequencies: instant, daily digest, weekly digest. |

### Catalog

| Model | Key fields | Notes |
| --- | --- | --- |
| `Service` | `name` (unique), `description`, `category` | Classifies requests and drives matching. Categories: home care, cleaning/organization, building, installation/maintenance, backyard/outdoor, moving. |

### Requests

| Model | Key fields | Notes |
| --- | --- | --- |
| `ServiceRequest` | `client`, `service`, `title`, `description`, `status`, `city`, `state`, `neighborhood`, `postal_code`, `address_line` (private), `latitude`/`longitude`, `budget_min`, `budget_max`, `flexible_schedule`, `expires_at`, `created_at` | Statuses: open, awarded, completed, cancelled, expired. Indexed by status/service, state/city and expiry. Check: `budget_max >= budget_min` when both set. |
| `RequestTimeWindow` | `service_request`, `window_start`, `window_end` | Preferred windows; ignored when `flexible_schedule` is true. Check: end after start. |
| `RequestAttachment` | `service_request`, `file`, `caption` | Photos and documents. |
| `RequestStatusHistory` | `service_request`, `previous_status`, `new_status`, `changed_by`, `changed_at` | Newest first. |

### Bids, quotes and messages

| Model | Key fields | Notes |
| --- | --- | --- |
| `Bid` | `service_request`, `provider`, `version`, `pricing_model` (`fixed`, `budget`), `price`, `visit_fee`, `deductible_visit_fee`, `proposed_start`, `proposed_end`, `conditions`, `warranty_terms`, `message`, `status`, `created_at`, `expires_at` | Unique `(request, provider, version)`. Partial unique constraint: one `submitted` bid per `(request, provider)` (BR9). Fixed bids require a price. No calendar validation (BR10). |
| `Quote` | `bid`, `version`, `description`, `price`, `duration`, `warranty_terms`, `status`, `created_at`, `expires_at` | Belongs to a Budget bid. Unique `(bid, version)`. Statuses: draft, sent, accepted, rejected, expired. |
| `QuoteItem` | `quote`, `description`, `quantity`, `unit_price` | Line items. |
| `Message` | `service_request`, `provider`, `sender`, `body`, `sent_at` | Thread identified by `(service_request, provider)`; indexed by thread and time. |

### Matching and notifications

| Model | Key fields | Notes |
| --- | --- | --- |
| `RequestMatch` | `service_request`, `provider`, `matched_at`, `notified_at`, `viewed_at`, `dismissed_at` | Unique per `(request, provider)` (BR04); feeds Recommendations and digests. |
| `Notification` | `recipient_user`, `title`, `message`, `type`, `created_at`, `read_at` | Types: request match, bid, quote, booking, payment, warranty claim, message, review, system. Newest first; indexed for unread lookups. |

### Bookings, payments, warranties and feedback

| Model | Key fields | Notes |
| --- | --- | --- |
| `Booking` | `service_request`, `bid`, `quote` (nullable), `kind` (`visit`, `execution`), `start_datetime`, `end_datetime`, `status`, `warranty_terms`, `created_at` | Created only by accepting a bid or quote. Statuses: scheduled, in_progress, awaiting_client_confirmation, completed, cancelled, disputed. Unique `(bid, kind)`; end after start. |
| `Payment` | `booking`, `client`, `provider`, `amount`, `status`, `payment_provider_reference`, `paid_at`, `released_at`, `created_at` | Statuses: pending, paid, held, released, refunded, disputed. Booking-level payment lifecycle. |
| `WarrantyClaim` | `booking`, `client`, `description`, `status`, `provider_response`, `resolution`, `submitted_at`, `resolved_at` | Statuses: submitted, under review, resolved, rejected. |
| `WarrantyClaimAttachment` | `warranty_claim`, `file`, `caption` | Evidence for a claim. |
| `Review` | `client`, `service_request` (1:1), `provider`, `rating` (1–5), `comment`, `created_at` | One review per completed request. |

### Removed from v1

`Professional`, `EmploymentRelationship`, `WorkingSchedule`, `Team`, `ExecutorUnit`,
`BookingAssignment`, `ProviderService`, `ServiceExecutorUnit`, `PricingConfiguration`,
`HourlyPricing`, `BudgetPricing`, `FixedPricing`. Pricing now lives in `Bid` and `Quote`;
matching data lives in `ProviderSpecialty` and `ProviderServiceArea`.

---

## 6. API reference

Base path: **`/api/v1/`**

Paths are defined **without a trailing slash**. Use the exact paths below.

Status legend:

- **Implemented** — real behavior.
- **Placeholder** — returns fixed JSON; no database access.
- **Not implemented** — route exists and returns `501 {"detail": "not implemented."}`.

### Auth and users

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/auth/register` | Implemented | Body: `email`, `username`, `password`, `name` (optional); returns `201` with the user and tokens |
| `POST` | `/auth/login` | Implemented | Body: `email`, `password`; returns `access` + `refresh` tokens |
| `POST` | `/auth/refresh` | Implemented | Body: `{"refresh": "<token>"}`; returns a new access token (and a rotated refresh token) |
| `POST` | `/auth/logout` | Implemented | Body: `{"refresh": "<token>"}`; blacklists the refresh token |
| `GET` | `/users/me` | Implemented | Requires JWT; returns `{"id": <id>, "email": "<email>", "username": "<username>"}` |
| `PATCH` | `/users/me` | Not implemented | Edit profile, including picture |

### Catalog (public)

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/categories` | Placeholder | Returns `{"categories": []}` |
| `GET` | `/services` | Placeholder | Returns `[]`; filtering by `?category=` not implemented |
| `GET` | `/services/{id}` | Placeholder | Returns `{"id": <id>}` |
| `GET` | `/providers` | Placeholder | Returns `[]` |
| `GET` | `/providers/{id}` | Not implemented | Public provider profile |
| `GET` | `/providers/{id}/reviews` | Placeholder | Returns `[]` |

### Provider setup and alerts

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET/PATCH` | `/providers/{id}` | Not implemented | Read/update provider profile |
| `GET/POST` | `/providers/{id}/admins` | Not implemented | List/add provider admins |
| `DELETE` | `/providers/{id}/admins` | Not implemented | Remove provider admin |
| `GET/POST` | `/providers/{id}/specialties` | Not implemented | List/add specialties |
| `GET/POST` | `/providers/{id}/service-areas` | Not implemented | List/add service areas |
| `GET/PUT` | `/providers/{id}/notification-preferences` | Not implemented | Read/replace alert settings |

### Provider marketplace and recommendations

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/marketplace/requests` | Not implemented | Filters: `service`, `city`, `budget_max`, `from`, `to`, `has_bid` |
| `GET` | `/marketplace/requests/{id}` | Not implemented | Marketplace view; exact address hidden |
| `GET` | `/matches` | Not implemented | Filter `status`: new, viewed, dismissed |
| `POST` | `/matches/{id}/dismiss` | Not implemented | Dismiss a recommendation |

### Service requests, bids and messages

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST/GET` | `/service-requests` | Not implemented | Create/list the Client's requests |
| `GET/PATCH` | `/service-requests/{id}` | Not implemented | Owner view; exact address included |
| `POST` | `/service-requests/{id}/cancel` | Not implemented | Cancel before award |
| `GET` | `/service-requests/{id}/history` | Not implemented | Status history, newest first |
| `POST/GET` | `/service-requests/{id}/bids` | Not implemented | Submit/list bids on a request |
| `GET` | `/bids/{id}` | Not implemented | Bid detail |
| `POST` | `/bids/{id}/revise` | Not implemented | New bid version; previous superseded |
| `POST` | `/bids/{id}/withdraw` | Not implemented | Withdraw an active bid |
| `POST` | `/bids/{id}/accept` | Not implemented | Atomic: booking, awarded request, reject others |
| `POST` | `/bids/{id}/reject` | Not implemented | Reject an individual bid |
| `GET/POST` | `/service-requests/{id}/messages?provider=` | Not implemented | Client ↔ provider thread |
| `POST/GET` | `/bids/{id}/quotes` | Not implemented | Register/list quotes for a Budget bid |
| `POST` | `/quotes/{id}/accept` | Not implemented | Accept quote; creates execution booking |
| `POST` | `/quotes/{id}/reject` | Not implemented | Reject quote |

### Bookings, payments and warranties

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/bookings` | Not implemented | List the user's bookings |
| `GET` | `/bookings/{id}` | Not implemented | Booking detail |
| `POST` | `/bookings/{id}/cancel` | Not implemented | Cancel before the service |
| `POST` | `/bookings/{id}/mark-complete` | Not implemented | Provider marks the service complete |
| `POST` | `/bookings/{id}/confirm-completion` | Not implemented | Client confirms completion |
| `POST` | `/bookings/{id}/report-issue` | Not implemented | Client reports a problem; pauses payout |
| `POST` | `/bookings/{id}/payments` | Not implemented | Client pays through ZigZig |
| `GET` | `/payments/{id}` | Not implemented | Payment detail |
| `POST/GET` | `/bookings/{id}/warranty-claims` | Not implemented | Register/list warranty claims |
| `GET` | `/warranty-claims/{id}` | Not implemented | Claim detail with evidence and messages |
| `POST` | `/warranty-claims/{id}/respond` | Not implemented | Provider response |
| `POST` | `/warranty-claims/{id}/resolve` | Not implemented | Resolve or reject a claim |
| `POST` | `/service-requests/{id}/review` | Not implemented | Review the provider after completion |

### Notifications

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/notifications` | Not implemented | Filters: `?unread=true`, `?type=` |
| `POST` | `/notifications/{id}/read` | Not implemented | Mark one notification read |
| `POST` | `/notifications/read-all` | Not implemented | Mark all notifications read |

### Auth examples

#### Register

```http
POST /api/v1/auth/register
Content-Type: application/json

{"email": "user@example.com", "username": "user_handle", "password": "<password>", "name": "User Name"}
```

- `201` on success with `{"user": {"id", "email", "username"}, "refresh": "<token>", "access": "<token>"}`.
- `400` when `email`, `username` or `password` is missing, when the username is invalid, or
  when the password fails Django's validators (`{"detail": [...]}`).
- `409` when the email is already registered (`{"detail": "email already registered."}`).
- `409` when the username is already taken, compared case-insensitively
  (`{"detail": "username already taken."}`).

#### Login

```http
POST /api/v1/auth/login
Content-Type: application/json

{"email": "user@example.com", "password": "<password>"}
```

- `200` with `{"refresh": "<token>", "access": "<token>"}` on success.
- `401 {"detail": "invalid credentials."}` on failure (including inactive users).

#### Refresh

```http
POST /api/v1/auth/refresh
Content-Type: application/json

{"refresh": "<refresh_token>"}
```

- `200` with a new `access` token and, because `ROTATE_REFRESH_TOKENS` is enabled, a new
  `refresh` token.
- `400` when the `refresh` field is missing (it is required).
- `401` when the refresh token is invalid or expired.

#### Logout

```http
POST /api/v1/auth/logout
Content-Type: application/json

{"refresh": "<refresh_token>"}
```

- `200 {"detail": "logged out."}` on success.
- `400 {"detail": "refresh token is required."}` if the token is missing.
- `400 {"detail": "invalid or expired refresh token."}` if the token cannot be blacklisted.

#### Authenticated request

```http
GET /api/v1/users/me
Authorization: Bearer <access_token>
```

- `200 {"id": <id>, "email": "<email>", "username": "<username>"}`.
- `401` if the access token is missing, invalid, or expired.

---

## 7. Development workflow

### Checks and migrations

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

### Database lifecycle

```powershell
docker compose up -d db
docker compose ps
docker compose down          # keeps the volume
docker compose down -v       # deletes the data volume
```

### Running the server

```powershell
.\.venv\Scripts\python.exe manage.py runserver
```

The API is served at `http://127.0.0.1:8000/api/v1/`.

### Django admin

The admin site is mounted at `/admin/`, but `api/admin.py` currently registers no models.
Register the v2 models there to manage them from the admin UI.

### Tests

`api/tests.py` contains **21 authentication tests** built with DRF `APITestCase`:

- registration: success, tokens, username, optional name, required fields, invalid
  username, weak password, duplicate email, duplicate username;
- login: success, wrong password, unknown email, inactive user;
- refresh: rotation, missing token, invalid token;
- logout: blacklisting (and reuse rejection), missing token, invalid token;
- current user: authentication required, valid token, invalid token.

```powershell
.\.venv\Scripts\python.exe manage.py test api -v 2
```

Expected result: `Ran 21 tests ... OK`.

### CI/CD (GitHub Actions)

GitHub Actions workflows live in `.github/workflows/`:

| Workflow | Trigger | What it does |
| --- | --- | --- |
| `CI` (`ci.yml`) | push to `main`, pull requests, and reusable calls | Starts PostgreSQL 16, installs dependencies, runs `manage.py check`, `makemigrations --check --dry-run`, the test suite, and a Docker image build |
| `CD` (`cd.yml`) | push of a `v*` tag or manual dispatch | Reuses `CI`, builds the production image with Buildx, and publishes it to GitHub Container Registry (GHCR) |

The container image is defined by `Dockerfile` (Python 3.14 slim, Gunicorn,
non-root user) and is published as:

```text
ghcr.io/edubgou/zigzig:<version>
ghcr.io/edubgou/zigzig:<major>.<minor>
ghcr.io/edubgou/zigzig:sha-<commit>
ghcr.io/edubgou/zigzig:latest   # tag builds only
```

Create a release by pushing a tag:

```powershell
git tag v1.0.0
git push origin v1.0.0
```

To run the published image, provide the same environment variables as the app and run
migrations before starting the container:

```powershell
docker run --rm --env-file .env.production ghcr.io/edubgou/zigzig:latest python manage.py migrate
docker run -p 8000:8000 --env-file .env.production ghcr.io/edubgou/zigzig:latest
```

At minimum, `.env.production` must set `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`,
`POSTGRES_*` and `DB_HOST`. The GHCR package is private by default; authenticate with
`docker login ghcr.io` (personal access token with `read:packages`) or make the package
public in the repository settings.

`Dependabot` (`.github/dependabot.yml`) opens weekly pull requests for pip, Docker and
GitHub Actions updates.

---

## 8. Known limitations and next steps

1. **Most v2 domain endpoints return `501`.** Provider setup, matching, requests, bids,
   quotes, messages, bookings, payments, warranties, reviews and notifications are stubs.
   Implement them with DRF serializers, viewsets and permission classes.
2. **Plain Django stubs bypass DRF.** JWT authentication, `IsAuthenticated` and throttling
   are only enforced on `/auth/*` and `/users/me`.
3. **Login throttling is not active.** The `5/min` rate is defined but no throttle class is
   attached to the login view.
4. **No matching job or alert delivery.** `RequestMatch` and `Notification` exist but nothing
   populates them yet. Matching should be idempotent on the unique `(request, provider)`
   constraint and run outside the request cycle.
5. **Address privacy is not implemented in views.** There are no owner/marketplace
   serializers yet, so `address_line` is only protected by the model's existence, not by
   response shaping.
6. **No atomic accept flow.** Accepting a bid/quote is not implemented; when built it must
   be transactional and reject competing bids.
7. **Admin is empty.** Register the v2 models in `api/admin.py`.
8. **Media is not configured.** Add `MEDIA_ROOT` and `MEDIA_URL` for profile pictures,
   request attachments and warranty evidence.
9. **CORS is not configured.** Add `CORS_ALLOWED_ORIGINS` for the frontend origin.
10. **`ALLOWED_HOSTS` is empty by default.** Set `DJANGO_ALLOWED_HOSTS` in non-debug
    environments (the container image returns `400` for unknown hosts).
11. **No trailing slashes.** Routes are defined without a trailing slash; clients must use
    the exact paths listed above.

---

## 9. Security notes

- Keep `DJANGO_SECRET_KEY` and database credentials in `.env`; `.env` is ignored by Git.
- Do not commit `.env`, the virtual environment, or database volumes.
- Set `DJANGO_DEBUG=False` and a real `DJANGO_ALLOWED_HOSTS` list in production.
- Use HTTPS and secure cookie/CSRF settings in production.
- The exact address must never appear in marketplace or match-notification responses;
  enforce this with dedicated serializers (BR07, BR15).
