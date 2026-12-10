# ZigZig — Project Documentation

> **AI-generated documentation:** This document was partially generated with AI assistance. It reflects the repository state at the time of writing and should be reviewed and maintained as the project evolves.

This document describes the architecture, configuration, data model, API surface, and current implementation status of the ZigZig backend.

---

## 1. Overview

ZigZig is a service scheduling platform. The backend exposes a versioned REST-style API under `/api/v1/` that supports:

- user registration and JWT authentication;
- a public catalog of categories, services, providers, and provider offerings;
- provider administration (admins, professionals, teams, executor units, pricing);
- service requests, quotes, and status history;
- bookings, executor assignments, and reviews;
- user notifications.

The domain is designed around these rules:

- Status changes are explicit `POST` actions (`/accept`, `/reject`, `/cancel`, `/complete`) so permissions and history can be validated per transition.
- Accepting a quote creates the booking. There is no `POST /bookings`.
- When a provider offering uses `automatic` acceptance and a slot is free, the request is accepted at creation time.
- Availability is a read-only computed endpoint that applies provider/team/unit rules.

Product requirements, the glossary, pricing models, and business rules BR01–BR14 are documented in [CONTEXT.md](CONTEXT.md).

---

## 2. Architecture

| Component | Responsibility |
| --- | --- |
| `Backend/` | Django project package: settings, root URL configuration, WSGI/ASGI entry points |
| `api/` | Single Django app containing all domain models, routes, and views |
| PostgreSQL | Primary datastore, run through Docker Compose |
| SimpleJWT | Access/refresh tokens and refresh-token blacklist |
| DRF | API toolkit; auth/user views use DRF function views, the remaining views are plain Django functions |

### Request flow

```text
HTTP request
  → Backend/urls.py            (prefix: /api/v1/)
  → api/urls.py                (route table)
  → api/views.py               (DRF function views for auth/users; plain Django stubs elsewhere)
  → api/models.py              (ORM models)
  → PostgreSQL
```

### Current implementation style

The project is in early development. The **authentication and user slice is implemented**
using DRF function views (`@api_view`) and DRF `Response` objects:

- `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, and `POST /auth/logout`
  are implemented with `AllowAny`.
- `GET /users/me` is implemented and requires a valid JWT (`IsAuthenticated`).

Everything else is still a stub. Catalog, provider management, requests, quotes, bookings,
reviews, availability, and notifications return placeholder JSON or no response. Those
views are plain Django functions and are **not** wrapped by DRF, so DRF authentication,
permissions, and throttling do not apply to them. There are no serializers or DRF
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

Docker Compose also reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_PORT` from `.env`.

### Authentication settings

| Setting | Value |
| --- | --- |
| `AUTH_USER_MODEL` | `api.User` |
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
> (`/auth/*` and `/users/me`). The remaining plain Django views bypass DRF entirely. No
> `DEFAULT_THROTTLE_CLASSES` are configured and the `login` view does not declare a throttle
> class, so the `5/min` login rate is defined but **not enforced** yet.

### Other settings

- `ALLOWED_HOSTS = []` (development only).
- `CorsMiddleware` is enabled, but `CORS_ALLOWED_ORIGINS` is not configured.
- Email backend is the console backend (`MAILERS`).
- `MEDIA_ROOT` / `MEDIA_URL` are not configured even though `User.profile_picture` is an
  `ImageField`.

---

## 4. Database

- Engine: `django.db.backends.postgresql`
- Docker image: `postgres:16-alpine`
- Container: `zigzig-postgres`
- Volume: `zigzig_postgres_data`
- Health check: `pg_isready`

### Migrations

| App | Migration | Status |
| --- | --- | --- |
| `api` | `0001_initial` | Created and applied |
| `auth`, `admin`, `contenttypes`, `sessions` | Django built-ins | Applied |
| `token_blacklist` | SimpleJWT built-ins | Applied |

If `AUTH_USER_MODEL` changes after the first migration, Django will report an
`InconsistentMigrationHistory`. In development with no data, reset the database and re-run migrations.

---

## 5. Data model

All models are defined in `api/models.py`.

### Users and providers

| Model | Key fields | Notes |
| --- | --- | --- |
| `User` | `email`, `name`, `phone`, `profile_picture`, `created_at`, `is_active`, `is_staff` | Custom user; email is the login field; inherits `PermissionsMixin` |
| `Provider` | `name`, `type` (`individual`, `company`) | Service business or individual provider |
| `ProviderAdmin` | `user`, `provider` | Unique per user/provider pair |
| `Professional` | `user` (1:1), `status` (`active`, `inactive`) | A person who can be employed by providers |
| `EmploymentRelationship` | `professional`, `provider`, `start_time`, `end_time` | Employment history |
| `WorkingSchedule` | `professional`, `weekday`, `start_time`, `end_time` | Weekly availability |
| `Team` | `name`, `provider`, `status` | Groups of professionals/units |
| `ExecutorUnit` | `provider`, `type` (`individual`, `team`), `team`, `priority`, `status` | Unit that executes bookings |

### Catalog and pricing

| Model | Key fields | Notes |
| --- | --- | --- |
| `Service` | `name`, `description`, `category` | Category choices: home care, cleaning/organization, building, installation/maintenance, backyard/outdoor, moving |
| `ProviderService` | `provider`, `service`, `pricing_model`, `acceptance_mode`, `min_notice`, `max_booking_horizon` | A provider offering; unique per provider/service |
| `ServiceExecutorUnit` | `provider_service`, `executor_unit` | Links units to an offering |
| `PricingConfiguration` | `provider_service` (1:1), `pricing_model` | One configuration per offering |
| `HourlyPricing` | `hourly_rate`, `min_hours`, `max_hours`, `buffer_time` | For `hourly` pricing |
| `BudgetPricing` | `visit_fee`, `deductible_visit_fee`, `visit_duration` | For `budget` pricing |
| `FixedPricing` | `price`, `duration`, `buffer_time`, `conditions` | For `fixed` pricing |

`PricingModel` values: `hourly`, `budget`, `fixed`.
`ProviderService.AcceptanceMode` values: `automatic`, `manual`.

### Requests, quotes, and bookings

| Model | Key fields | Notes |
| --- | --- | --- |
| `ServiceRequest` | `client`, `provider_service`, `description`, `requested_start_datetime`, `requested_end_datetime`, `status`, `created_at`, `expires_at` | Statuses: pending, quoted, accepted, rejected, cancelled, expired, completed |
| `Quote` | `service_request`, `version`, `description`, `price`, `duration`, `status`, `created_at`, `expires_at` | Unique version per request; statuses: draft, sent, accepted, rejected, expired |
| `QuoteItem` | `quote`, `description`, `quantity`, `unit_price` | Line items |
| `Booking` | `request`, `start_datetime`, `end_datetime`, `status` | Statuses: scheduled, in progress, completed, cancelled |
| `BookingAssignment` | `booking`, `executor_unit` | Unique per booking/unit |
| `RequestStatusHistory` | `service_request`, `previous_status`, `new_status`, `changed_by`, `changed_at` | Ordered newest first |

### Feedback and notifications

| Model | Key fields | Notes |
| --- | --- | --- |
| `Review` | `client`, `service_request` (1:1), `rating` (1–5), `comment`, `created_at` | One review per completed request |
| `Notification` | `recipient_user`, `title`, `message`, `type`, `created_at`, `read_at` | Types: request, quote, booking, review, system; ordered newest first |

---

## 6. API reference

Base path: **`/api/v1/`**

Paths are defined **without a trailing slash**. Use the exact paths below.

Status legend:

- **Implemented** — real behavior.
- **Placeholder** — returns fixed JSON; no database access.
- **Not implemented** — view exists but returns no response (`pass`), causing a 500.

### Auth and users

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/auth/register` | Implemented | Body: `email`, `password`, `name` (optional); returns `201` with the user and tokens |
| `POST` | `/auth/login` | Implemented | Body: `email`, `password`; returns `access` + `refresh` tokens |
| `POST` | `/auth/refresh` | Implemented | Body: `{"refresh": "<token>"}`; returns a new access token (and a rotated refresh token) |
| `POST` | `/auth/logout` | Implemented | Body: `{"refresh": "<token>"}`; blacklists the refresh token |
| `GET` | `/users/me` | Implemented | Requires JWT; returns `{"id": <id>, "email": "<email>"}` |
| `PATCH` | `/users/me` | Not implemented | Edit profile, including picture |

### Catalog (public)

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/categories` | Placeholder | Returns `{"categories": []}` |
| `GET` | `/services` | Placeholder | Returns `[]`; filtering by `?category=` not implemented |
| `GET` | `/services/{id}` | Placeholder | Returns `{"id": <id>}` |
| `GET` | `/providers` | Placeholder | Returns `[]` |
| `GET` | `/providers/{id}` | Placeholder | Returns `{"id": <id>}` |
| `PATCH` | `/providers/{id}` | Not implemented | Edit provider |
| `GET` | `/providers/{id}/services` | Placeholder | Returns `[]` |
| `POST` | `/providers/{id}/services` | Not implemented | Offer a service |
| `GET` | `/providers/{id}/reviews` | Placeholder | Returns `[]` |
| `GET` | `/provider-services/{id}` | Placeholder | Returns `{"id": <id>}` |
| `PATCH` | `/provider-services/{id}` | Not implemented | Edit offering |
| `DELETE` | `/provider-services/{id}` | Not implemented | Remove offering |
| `GET` | `/provider-services/{id}/availability?from=&to=` | Not implemented | Computed schedule slots |

### Provider management

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/providers/{id}/admins` | Placeholder | Returns `[]` |
| `POST` | `/providers/{id}/admins` | Not implemented | Add provider admin |
| `DELETE` | `/providers/{id}/admins` | Not implemented | Remove provider admin |
| `GET` | `/providers/{id}/professionals` | Placeholder | Returns `[]` |
| `POST` | `/providers/{id}/professionals` | Not implemented | Add employment relationship |
| `PATCH` | `/providers/{id}/professionals` | Not implemented | Update employment relationship |
| `GET` | `/professionals/{id}/schedule` | Placeholder | Returns `{"professional_id": <id>, "schedule": []}` |
| `PUT` | `/professionals/{id}/schedule` | Not implemented | Replace working schedule |
| `GET` | `/providers/{id}/teams` | Placeholder | Returns `[]` |
| `POST` | `/providers/{id}/teams` | Not implemented | Create team |
| `PATCH` | `/providers/{id}/teams` | Not implemented | Update team |
| `GET` | `/providers/{id}/executor-units` | Placeholder | Returns `[]` |
| `POST` | `/providers/{id}/executor-units` | Not implemented | Create executor unit |
| `PATCH` | `/providers/{id}/executor-units` | Not implemented | Update executor unit |
| `GET` | `/provider-services/{id}/pricing` | Not implemented | Read pricing configuration |
| `PUT` | `/provider-services/{id}/pricing` | Not implemented | Set pricing configuration |
| `GET` | `/provider-services/{id}/executor-units` | Not implemented | List linked executor units |
| `PUT` | `/provider-services/{id}/executor-units` | Not implemented | Replace linked executor units |

### Requests, quotes, and history

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `POST` | `/service-requests` | Not implemented | Create request (may auto-accept) |
| `GET` | `/service-requests` | Placeholder | Returns `[]` |
| `GET` | `/service-requests/{id}` | Placeholder | Returns `{"id": <id>}` |
| `POST` | `/service-requests/{id}/accept` | Not implemented | Provider accepts (manual mode) |
| `POST` | `/service-requests/{id}/reject` | Not implemented | Provider rejects |
| `POST` | `/service-requests/{id}/cancel` | Not implemented | Client cancels |
| `GET` | `/service-requests/{id}/history` | Placeholder | Returns `[]` |
| `POST` | `/service-requests/{id}/quotes` | Not implemented | Send quote with items |
| `GET` | `/service-requests/{id}/quotes` | Placeholder | Returns `[]` |
| `GET` | `/quotes/{id}` | Placeholder | Returns `{"id": <id>}` |
| `POST` | `/quotes/{id}/accept` | Not implemented | Accept quote; creates booking |
| `POST` | `/quotes/{id}/reject` | Not implemented | Reject quote |

### Bookings and reviews

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/bookings` | Placeholder | Returns `[]` |
| `GET` | `/bookings/{id}` | Placeholder | Returns `{"id": <id>}` |
| `PUT` | `/bookings/{id}/assignments` | Not implemented | Assign executor units |
| `POST` | `/bookings/{id}/cancel` | Not implemented | Cancel booking |
| `POST` | `/bookings/{id}/complete` | Not implemented | Mark completed |
| `POST` | `/service-requests/{id}/review` | Not implemented | Review a completed request |

### Notifications

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| `GET` | `/notifications` | Placeholder | Returns `[]`; `?unread=true` not implemented |
| `POST` | `/notifications/{id}/read` | Placeholder | Returns `{"id": <id>, "read": true}` |
| `POST` | `/notifications/read-all` | Placeholder | Returns `{"updated": 0}` |

### Auth examples

#### Register

```http
POST /api/v1/auth/register
Content-Type: application/json

{"email": "user@example.com", "password": "<password>", "name": "User Name"}
```

- `201` on success with `{"user": {"id", "email"}, "refresh": "<token>", "access": "<token>"}`.
- `400` when `email` or `password` is missing, or when the password fails Django's
  validators (`{"detail": [...]}`).
- `409` when the email is already registered (`{"detail": "email already registered."}`).

#### Login

```http
POST /api/v1/auth/login
Content-Type: application/json

{"email": "user@example.com", "password": "<password>"}
```

- `200` with `{"refresh": "<token>", "access": "<token>"}` on success.
- `401 {"detail": "invalid credentials."}` on failure.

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

- `200 {"id": <id>, "email": "<email>"}`.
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

### Django admin

The admin site is mounted at `/admin/`, but `api/admin.py` currently registers no models.
Register the models there to manage them from the admin UI.

### Tests

There are no automated tests yet. `api/tests.py` is the default placeholder.

---

## 8. Known limitations and next steps

1. **Most views are not implemented.** Auth and user endpoints are functional; catalog,
   provider management, requests, quotes, bookings, reviews, availability, and
   notifications are still placeholders or `pass` stubs. Convert them into real logic,
   preferably with DRF serializers, viewsets, and permissions.
2. **Most views bypass DRF.** Only the auth/user views are DRF-decorated, so JWT
   authentication, `IsAuthenticated`, and throttling are not enforced on the remaining
   plain Django views.
3. **Login throttling is not active.** The `5/min` rate is defined but no throttle class
   is attached to the login view.
4. **Admin is empty.** Register the domain models in `api/admin.py`.
5. **Media is not configured.** Add `MEDIA_ROOT` and `MEDIA_URL` for profile pictures.
6. **CORS is not configured.** Add `CORS_ALLOWED_ORIGINS` for the frontend origin.
7. **`ALLOWED_HOSTS` is empty.** Configure it for non-debug environments.
8. **No tests.** Add API and model tests before relying on the endpoints.
9. **No trailing slashes.** Routes are defined without a trailing slash; clients must use the exact paths listed above.

---

## 9. Security notes

- Keep `DJANGO_SECRET_KEY` and database credentials in `.env`; `.env` is ignored by Git.
- Do not commit `.env`, the virtual environment, or database volumes.
- Set `DJANGO_DEBUG=False` and a real `ALLOWED_HOSTS` list in production.
- Use HTTPS and secure cookie/CSRF settings in production.
