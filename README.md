# ZigZig — Service Marketplace API

[![CI](https://github.com/EduBGou/ZigZig/actions/workflows/ci.yml/badge.svg)](https://github.com/EduBGou/ZigZig/actions/workflows/ci.yml)
[![CD](https://github.com/EduBGou/ZigZig/actions/workflows/cd.yml/badge.svg)](https://github.com/EduBGou/ZigZig/actions/workflows/cd.yml)

Django + PostgreSQL backend for a request-driven service marketplace. Clients publish service requests, providers send bids, and an accepted bid becomes a booking with upfront payment, payout after completion, and warranty tracking.

> **Status:** early development. The v2 data model, initial migration, URL routing, JWT authentication, provider profile CRUD and 43 API tests are in place. The remaining v2 domain endpoints are registered but return `501 Not Implemented` — see [DOCUMENTATION.md](DOCUMENTATION.md) for the exact status of every endpoint.

> **AI-generated documentation:** This document was partially generated with AI assistance. It reflects the repository state at the time of writing and should be reviewed and maintained as the project evolves.

## Tech stack

| Layer | Technology |
| --- | --- |
| Language | Python 3.14 |
| Framework | Django 6.1.3 |
| API toolkit | Django REST Framework 3.18 (configured; domain views are still plain Django stubs) |
| Authentication | SimpleJWT 5.5 (access + refresh, token blacklist) |
| Database | PostgreSQL 16 (Docker) |
| DB driver | psycopg 3 |
| Images | Pillow |

## Quick start (Windows PowerShell)

### Prerequisites

- Python 3.14+
- Docker Desktop

### 1. Install dependencies

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure the environment

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set at least:

```dotenv
DJANGO_SECRET_KEY=replace-with-a-long-random-string
POSTGRES_DB=backend
POSTGRES_USER=backend
POSTGRES_PASSWORD=backend
POSTGRES_PORT=5432
DB_HOST=localhost
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
```

`.env` is ignored by Git. Never commit it.

### 3. Start PostgreSQL

```powershell
docker compose up -d db
```

### 4. Migrate and run

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver
```

The API is served at `http://127.0.0.1:8000/api/v1/`.

### 5. Run the tests

```powershell
.\.venv\Scripts\python.exe manage.py test api -v 2
```

## Project layout

```text
ZigZig/
├── Backend/                 # Django project (settings, root URLs, WSGI/ASGI)
│   ├── settings.py
│   ├── urls.py              # mounts the API at /api/v1/
│   ├── asgi.py
│   └── wsgi.py
├── api/                     # Main Django app
│   ├── models.py            # v2 marketplace models
│   ├── urls.py              # v2 API routes
│   ├── views.py             # Auth + provider profile implementation, domain stubs
│   ├── serializers.py       # Provider serializers
│   ├── permissions.py       # IsProviderAdmin
│   ├── services/
│   │   └── service_requests.py  # Expiration logic used by views and commands
│   ├── tests.py             # 43 API tests
│   ├── admin.py
│   └── migrations/
│       └── 0001_initial.py  # v2 schema
├── docker-compose.yml       # PostgreSQL 16 service
├── Dockerfile               # Production image (Gunicorn)
├── .dockerignore
├── .github/
│   ├── workflows/
│   │   ├── ci.yml           # Checks + tests on push/PR
│   │   └── cd.yml           # Publish image to GHCR on tags
│   └── dependabot.yml       # Weekly dependency updates
├── requirements.txt
├── .env.example
├── manage.py
├── README.md
├── DOCUMENTATION.md
└── CONTEXT.md
```

## Common commands

```powershell
# Start / stop the database
docker compose up -d db
docker compose down

# Reset the database volume (development only, no business data)
docker compose down -v
docker compose up -d db

# Django
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

## CI/CD

GitHub Actions runs automatically:

- **CI** (`.github/workflows/ci.yml`) on push to `main` and on pull requests: PostgreSQL
  16 service, dependency install, `manage.py check`, missing-migration check, the
  43-test suite, and a Docker image build.
- **CD** (`.github/workflows/cd.yml`) on `v*` tags or manual dispatch: runs CI, then builds
  the `Dockerfile` image and publishes it to GitHub Container Registry as
  `ghcr.io/edubgou/zigzig`.

Cut a release by pushing a tag:

```powershell
git tag v1.0.0
git push origin v1.0.0
```

The published image runs Gunicorn as a non-root user. Supply configuration through
environment variables (`DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `POSTGRES_*`, `DB_HOST`)
and run migrations before starting it. See [DOCUMENTATION.md](DOCUMENTATION.md#cicd-github-actions)
for details.

## Documentation

- [DOCUMENTATION.md](DOCUMENTATION.md) — architecture, environment variables, v2 data model, complete endpoint reference, and known limitations.
- [CONTEXT.md](CONTEXT.md) — product overview, glossary, functional requirements, pricing models, and business rules BR01–BR26.
