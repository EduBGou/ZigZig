# ZigZig — Service Scheduling Platform API

Django + PostgreSQL backend for a service scheduling platform. Clients create service
requests, providers send quotes, and an accepted quote becomes a booking.

> **Status:** early development. The data model, migrations, URL routing, and project
> configuration are in place. Most API views are still stubs or placeholders — see
> [DOCUMENTATION.md](DOCUMENTATION.md) for the exact status of every endpoint.

> **AI-generated documentation:** This README and the accompanying documentation files
> were generated with AI assistance (IA) and should be reviewed and updated as the project
> evolves.

## Tech stack

| Layer | Technology |
| --- | --- |
| Language | Python 3.14 |
| Framework | Django 6.1.3 |
| API toolkit | Django REST Framework 3.18 (configured; views are still plain Django) |
| Authentication | SimpleJWT 5.5 (access + refresh, token blacklist) |
| Database | PostgreSQL 16 (Docker) |
| DB driver | psycopg 3 |
| Configuration | python-dotenv |
| CORS | django-cors-headers |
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

## Project layout

```text
ZigZig/
├── Backend/                 # Django project (settings, root URLs, WSGI/ASGI)
│   ├── settings.py
│   ├── urls.py              # mounts the API at /api/v1/
│   ├── asgi.py
│   └── wsgi.py
├── api/                     # Main Django app
│   ├── models.py            # Users, providers, catalog, requests, bookings, reviews
│   ├── urls.py              # All API routes
│   ├── views.py             # View stubs / placeholders
│   ├── admin.py
│   └── migrations/
│       └── 0001_initial.py
├── docker-compose.yml       # PostgreSQL 16 service
├── requirements.txt
├── .env.example
├── manage.py
├── README.md
├── DOCUMENTATION.md
└── LLM_CONTEXT.md
```

## Common commands

```powershell
# Start / stop the database
docker compose up -d db
docker compose down

# Django
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

## Documentation

- [DOCUMENTATION.md](DOCUMENTATION.md) — architecture, environment variables, data model,
  complete endpoint reference, and known limitations.
- [LLM_CONTEXT.md](LLM_CONTEXT.md) — product overview, glossary, functional requirements,
  pricing models, and business rules intended as context for LLM-assisted work.
