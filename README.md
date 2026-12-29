# Funded Backend

FastAPI backend for the Funded graduate funding discovery platform.

## Local development

```bash
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Tests require a separate Postgres test database via `DATABASE_URL_TEST` (see
`.env.example`).

## Creating the first admin

Promote an existing verified user to administrator:

```bash
uv run python -m app.cli make-admin user@example.com
```

The command is idempotent, refuses unknown/unverified/inactive users, and writes
an `admin_audit_log` row with `admin_user_id = NULL` and `action = make_admin`.
