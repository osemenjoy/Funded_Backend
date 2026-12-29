# ADR-003: Admin API patterns

**Status:** Accepted
**Date:** 2026-12-29

## Context

M3.5–M3.7 add an authenticated admin surface for universities, funding
opportunities/cycles, and professors. The surface needs one consistent auth
gate, validation rules, error format, audit trail, pagination, and safe
write/delete semantics. Verification endpoints are explicitly out of scope for
this batch.

## Decision

### Router-level admin gate

`app/modules/admin/router.py` is a single aggregator mounted at
`/api/v1/admin` with `Depends(get_current_admin)` applied at the router level.
It includes each domain's `admin_router.py`:

- `app/modules/universities/admin_router.py` at `/universities`
- `app/modules/funding/admin_router.py` at root (`/funding-opportunities`,
  `/funding-cycles`)
- `app/modules/professors/admin_router.py` at `/professors`

Each domain keeps its own `schemas.py` and `service.py`; routers stay thin.
Because the gate is router-level, a newly added admin route is protected by
default. The route-enumeration test in `tests/test_admin_foundation.py` walks
every path under `/api/v1/admin` and asserts anonymous → 401, non-admin → 403.
OpenAPI (`/docs`) groups endpoints by tag (`admin: universities`,
`admin: funding`, `admin: professors`).

### Schemas

Every entity has Create, partial Update (PATCH), and Read schemas. Requests use
`extra="forbid"` so unknown fields are rejected (422) rather than silently
ignored. Read-only state is returned only: `verification_status`,
`verified_at`, and opportunity `status` are not accepted on create/update;
publish/archive and verification flows own those transitions. Cycle updates
cannot accept verification fields either.

### Error envelope

`app/core/errors.py` defines `AppError` (`NotFoundError` → 404,
`ConflictError` → 409, `ValidationError` → 422) and global handlers that render:

```json
{"error": {"code": "string", "message": "string", "details": "optional"}}
```

- **404** for unknown route ids (`not_found`).
- **422** for schema validation and semantically invalid business input
  (`validation_error` or a specific code). 422 means "the request itself is
  invalid/unprocessable".
- **409** for conflicts with existing/current state (`conflict`,
  `duplicate_cycle`, `publish_blocked`, `last_professor`,
  `primary_affiliation_conflict`, `integrity_error`, ...). 409 means "the
  request is well-formed but conflicts with current resource state".
- **IntegrityError** (unique/FK/CHECK failures that reach the database) is
  always mapped to **409** and never 500. Services also roll back the session
  before translating.
- Existing auth `HTTPException` responses keep their `detail` key alongside the
  new `error` envelope for backward compatibility with existing tests/clients.

### Audit logging

`app/modules/admin/audit.py` provides `record_audit(db, admin_user, action,
entity_type, entity_id, changes)`. Services call it before a single `commit()`
so the change and audit row succeed or roll back together. `changes` contains
only fields that actually changed as `{field: {"from": x, "to": y}}`, converted
to JSON-safe primitives. Password/token/secret-like fields are stripped.
`admin_user_id` is nullable for CLI actions.

### No hard deletes; explicit lifecycle actions

- Universities: no DELETE; `POST /{id}/deactivate` and `/activate` soft-toggle
  `is_active`. Deactivated universities remain referenced by existing
  affiliations/cycles.
- Funding opportunities: no DELETE; `POST /{id}/archive`.
- Funding cycles: no DELETE; `POST /funding-cycles/{id}/close`.
- Professors: no DELETE and no deactivate endpoint — the `professors` table has
  no `is_active`/deactivation column (Task 0 finding).
- Affiliations are a child collection and can be removed from the professor.

### Publish as a separate action

`POST /funding-opportunities/{id}/publish` is separate from PATCH so publishing
is an explicit, auditable state transition. Publishing requires
`verification_status = verified`, `verified_at`, `source_url` (see ADR-004) and,
for `supervisor_funded_position`, at least one linked professor. The database
CHECK enforces the `source_url`/`verified_at` subset; the service checks all
conditions first to return a clear 409 listing every failing condition, and
enforces the professor rule which a single-row CHECK cannot express.

### Supervisor-funded position rules

`funding_type = supervisor_funded_position` creation requires at least one
existing `professor_id` (422); only this type may link professors (422);
removing the last linked professor is rejected (409). These are cross-table
rules (opportunity ↔ join table ↔ professor), so they cannot be expressed as a
PostgreSQL CHECK constraint (a CHECK can only see columns on the same row). They
therefore live in the service layer.

### Recruitment status 422 decision

`PATCH /professors/{id}` setting `recruitment_status = explicitly_recruiting`
is rejected with **422** unless at least one linked `supervisor_funded_position`
has a `source_url`. This is deliberately explicit: the API returns an error
instead of silently storing a different value than the client sent. Any actual
`recruitment_status` change sets `recruitment_verified_at = now`.

Unlinking the last position that has a `source_url` while status is
`explicitly_recruiting` automatically resets `recruitment_status` to `unknown`
in the same transaction, sets `recruitment_verified_at`, and writes an audit
row.

### Offset pagination for admin

List endpoints return `{items, total, limit, offset}` with `limit` default 25,
max 100. Admin lists use **offset pagination** because admin tables are small,
need total counts and arbitrary page jumps, and sort predictably. Public search
(later) will use **cursor pagination** (keyset) because result sets are large
and change frequently; offsets drift when rows are inserted/deleted and get
slow at high offsets.

### Replace semantics

`university_ids` on cycle create/update and `research_areas` on professor
create/update are full replacement sets: the submitted list is the complete new
set, not a delta. Omitted means "leave unchanged"; `[]` clears the set.

### First admin

`python -m app.cli make-admin <email>` promotes an existing verified, active
user to admin, is idempotent, refuses unknown/unverified/inactive users, and
writes an audit row with `admin_user_id = NULL`, `action = make_admin`.

## Consequences

- Consistent security, errors, pagination, and audit across admin domains.
- Extra service-layer validation duplicates some DB constraints to give good
  error messages and cover cross-table rules.
- Admin tokens remain the existing short-lived JWT access tokens; no new admin
  session mechanism.
- Known deferred items: rate limiting on admin/auth endpoints, verification
  endpoints (next batch), and generic duplicate-registration response.
