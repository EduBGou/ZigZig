# ZigZig — Technical Documentation

**Purpose:** Technical overview of the ZigZig backend, including architecture, configuration, data model, API conventions, development workflow and implementation status.

## 1. Overview

ZigZig is a request-driven service marketplace connecting Clients and Providers through service requests, bids and bookings.

The backend is built with Django and Django REST Framework (DRF), exposing a REST API under `/api/v1/`.

The system uses PostgreSQL for persistence and JWT authentication through SimpleJWT.

The backend covers:

- User authentication and provider management.
- Service requests and provider discovery.
- Matching and notifications.
- Bids, quotes and messaging.
- Bookings, payments and warranties.
- Reviews and service history.

Refer to `CONTEXT.md` for product requirements, domain definitions and business rules.

## 2. Architecture

| Component | Responsibility |
|---|---|
| `Backend/` | Django configuration, settings and root URL routing. |
| `api/` | Domain models, serializers, views, permissions and API routes. |
| `api/views/` | Domain view modules: auth, catalog, providers, marketplace, service requests, bids and placeholders. |
| `api/services/` | Service-layer domain operations shared by views and management commands. |
| PostgreSQL | Primary relational database. |
| Django REST Framework | API development, serialization and permissions. |
| drf-spectacular | OpenAPI 3 schema generation, Swagger UI and ReDoc. |
| SimpleJWT | Access and refresh token authentication. |
| Docker Compose | Local database infrastructure. |

### Request flow

HTTP request → URL routing → DRF views → serializers, permissions and services → Django ORM → PostgreSQL.

Domain operations involving important state transitions must enforce authorization and transactional consistency.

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

Authentication uses a custom `User` model (`api.User`).

- Email is the login credential.
- Username is a unique public identifier.
- Access tokens expire after 15 minutes.
- Refresh tokens expire after 7 days.
- Refresh-token rotation and blacklist support are enabled.
- Protected endpoints use JWT authentication.

The login throttle rate is configured but not currently enforced.

## 4. Data Model

All domain models are defined in `api/models.py`.

The database is organized into the following groups:

| Domain | Main models |
|---|---|
| Users and providers | `User`, `Provider`, `ProviderAdmin` |
| Provider configuration | `ProviderSpecialty`, `ProviderServiceArea`, `NotificationPreference` |
| Service catalog | `Service` |
| Requests | `ServiceRequest`, `RequestTimeWindow`, `RequestAttachment`, `RequestStatusHistory` |
| Marketplace | `RequestMatch`, `Bid`, `Quote`, `QuoteItem`, `Message` |
| Notifications | `Notification` |
| Agreements | `Booking` |
| Financial operations | `Payment` |
| Service assurance | `WarrantyClaim`, `WarrantyClaimAttachment`, `Review` |

Important database constraints include:

- Unique usernames and provider administration relationships.
- Unique provider specialties and service areas.
- One match per request/provider pair.
- One active bid per request/provider pair, with unique versions per provider.
- Requests track a `version`; bids record `request_version` and `requires_review` so stale bids cannot be accepted without provider revalidation.
- Referential integrity between requests, bids, quotes, bookings and payments.

The schema reflects the v2 domain model. Consult `api/models.py` for authoritative field definitions and constraints.

## 5. API Reference

Base path: `/api/v1/`

Routes are defined without trailing slashes.

OpenAPI documentation:

- `GET /api/schema` — OpenAPI 3.0.3 schema (YAML; use `Accept: application/json` for JSON).
- `/api/docs` (also `/swagger`) — Swagger UI with JWT bearer authorization.
- `/api/redoc` — ReDoc reference.

These documentation endpoints currently allow anonymous access; restrict them in production if they should not be public.

The API is organized into these resource groups:

| Resource | Main operations |
|---|---|
| Authentication | Registration, login, refresh and logout. |
| Users | Current-user profile. |
| Providers | Profile management and administrator management. |
| Provider configuration | Specialties, service areas and notification preferences. |
| Marketplace | Open request discovery with approximate location. |
| Service requests | Creation, editing, cancellation, history, time windows and attachments. |
| Bids | Submission, revision, provider review, withdrawal, acceptance and rejection. |
| Quotes | Creation, approval and rejection. |
| Messages | Client-provider communication. |
| Bookings | Listing, cancellation and completion. |
| Payments | Payment creation and status retrieval. |
| Warranties | Claims, evidence and resolution. |
| Notifications | Listing and read-status management. |
| Reviews | Provider feedback. |

Important API conventions:

- Use `POST` actions for explicit state transitions.
- Use `PATCH` for partial resource updates.
- Use `PUT` for complete configuration updates where appropriate.
- Use appropriate HTTP status codes for validation, authorization and conflict errors.
- Enforce authentication and role-based permissions on protected resources.

The generated OpenAPI schema is the authoritative endpoint reference.

## 6. Implementation Status

| Feature | Status |
|---|---|
| Registration and authentication | Implemented |
| JWT refresh and logout | Implemented |
| Current-user endpoint | Implemented (`GET`; `PATCH` pending) |
| Provider registration, profile CRUD and administrator management | Implemented |
| Service requests (create, edit, cancel, expiration, history, time windows, attachments) | Implemented |
| Marketplace discovery with address privacy | Implemented |
| Bids (submit, revise, review, withdraw, accept, reject) | Implemented |
| OpenAPI schema, Swagger UI and ReDoc | Implemented |
| Provider specialties and service areas | Pending |
| Notification preferences | Pending |
| Matching and notifications | Pending |
| Quotes and messaging | Pending |
| Bookings and payments | Pending |
| Warranty claims and reviews | Pending |

Requests auto-close on expiration when accessed or via `manage.py close_expired_requests`. Bid acceptance is transactional, rejects stale unreviewed bids, awards the request and creates a booking. Unimplemented endpoints return `501 Not Implemented`.

Automated tests cover authentication, provider profiles, service requests, marketplace privacy, bid lifecycle and OpenAPI documentation (80 tests).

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

**Critical privacy requirement:** The Client's exact address must never be exposed through marketplace responses or notifications. Only the Provider awarded the request may access it after bid acceptance.

**Critical consistency requirement:** Bid and quote acceptance must use database transactions to prevent multiple awards for the same request.