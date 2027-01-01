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

## Checking verification consistency

The record columns `verification_status` and `verified_at` are a cache of the
latest event in `verification_history`. Replay history and report records whose
columns disagree:

```bash
uv run python -m app.cli check-verification
```

It exits non-zero if any inconsistency is found. It reports two categories
separately: `unexplained state` (a non-default cached status or `verified_at`
with zero history rows) and `mismatch` (cached state differs from replayed
history).

## Admin API endpoints

All endpoints under `/api/v1/admin` require an admin Bearer access token.

| Method | Path | Description |
|---|---|---|
| GET/POST/PATCH | `/api/v1/admin/universities` (`/{university_id}`) | List/create/get/update universities |
| POST | `/api/v1/admin/universities/{university_id}/deactivate` | Soft deactivate university |
| POST | `/api/v1/admin/universities/{university_id}/activate` | Reactivate university |
| GET/POST/PATCH | `/api/v1/admin/funding-opportunities` (`/{opportunity_id}`) | List/create/get/update opportunities |
| POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/publish` | Publish (requires verified status, verified_at, source_url, and linked professor for supervisor-funded) |
| POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/archive` | Archive opportunity |
| GET/POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/cycles` | List/create cycles |
| PATCH | `/api/v1/admin/funding-cycles/{cycle_id}` | Update cycle |
| POST | `/api/v1/admin/funding-cycles/{cycle_id}/close` | Close cycle |
| GET/POST/PATCH | `/api/v1/admin/professors` (`/{professor_id}`) | List/create/get/update professors |
| POST/PATCH/DELETE | `/api/v1/admin/professors/{professor_id}/affiliations` (`/{affiliation_id}`) | Add/update/remove affiliation |
| POST/DELETE | `/api/v1/admin/professors/{professor_id}/positions/{opportunity_id}` | Link/unlink supervisor-funded position |
| POST/GET | `/api/v1/admin/verifications` | Create manual verification / list verification history |
| GET | `/api/v1/admin/verification-queue` | Records needing verification attention |

Full details: `docs/api.md`.

## Seed data import

See `seed/README.md` for the CSV format, validation rules, data entry rules,
and commands. Default is a dry run; writes require `--apply`:

```bash
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com --apply
```

Add `--verify` for recently human-checked rows and `--publish` to publish
verified opportunities through the publish gate.

## Documentation

- Admin API endpoint table: `docs/api.md`
- ADR index: `docs/adr/README.md`
- Admin API design decisions: `docs/adr/0003-admin-api.md`
- Verification design decisions: `docs/adr/0004-verification.md`
- Seed file format and commands: `seed/README.md`
- Database schema: `docs/schema.dbml`, `docs/m3-core-domain-design.md`, and
  the ER diagram `docs/m3-core-domain-er.md`
