# ADR-001: Modular monolith over microservices

**Status:** Accepted
**Date:** <today>

## Context

The backend will grow to cover auth, funding, professors, search,
saved items, applications, outreach, ingestion, verification,
notifications, and admin. A solo developer is building and operating it.

## Decision

Use a modular monolith: one FastAPI application, one deployment, one
database, with strict internal module boundaries.

Module layout:
- `app/core/` — cross-cutting concerns (`config.py`, `db.py`, `security.py`,
  `time.py`, `exceptions.py`)
- `app/modules/<domain>/` — one package per domain (e.g. `app/modules/auth/`,
  `app/modules/health/`) containing:
  - `router.py` — HTTP endpoints
  - `service.py` — business logic, called by routes
  - `repository.py` — database queries
  - `models.py` — SQLAlchemy models
  - `schemas.py` — Pydantic request/response models
  - `dependencies.py` — FastAPI dependencies (e.g. current-user guards)
  - `email.py` + `templates/` — transactional email rendering/sending
- `migrations/versions/` — Alembic migrations
- `tests/` — pytest suite

## Consequences

- **Good:** one CI pipeline, one deploy, one DB connection pool,
  simple local setup, fast iteration.
- **Good:** module boundaries still allow extracting a service later
  if a specific module grows.
- **Bad:** no independent scaling per module. Acceptable: the
  workload is read-heavy and low-traffic.
- **Bad:** no enforced boundary between modules at the language level.
  Mitigation: services import models, routes import services, models
  import nothing from routes or services. Enforce by review.