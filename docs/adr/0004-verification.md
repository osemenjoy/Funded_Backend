# ADR-004: Verification workflow

**Status:** Accepted
**Date:** 2026-12-29

## Context

M3.8/M3.9 add admin verification endpoints, a consistency checker, and a
stricter publish gate. The database already has `verification_status` and
`verified_at` on `funding_opportunities`, `funding_cycles`, and `professors`,
`recruitment_verified_at` on `professors`, and the append-only
`verification_history` table, plus `admin_audit_log`. No schema change is
needed for this milestone.

## Decision

### State on the record + append-only history

Each record stores its **current cached state** in
`verification_status` (`unverified | verified | needs_recheck | rejected |
stale`) and `verified_at`. Every verification event is appended to
`verification_history` with one target FK, resulting status, method (`manual |
automated`), optional evidence/notes, `verified_by`, and event `verified_at`.
History rows are append-only by convention: the verification service exposes no
update or delete functions.

The record columns exist so list/filter/queue queries are cheap. History is the
source of truth and lets us reconstruct and audit how the current state was
reached.

`professors.recruitment_verified_at` is separate from `verified_at`:
`recruitment_verified_at` records when `recruitment_status` (recruiting /
not recruiting / unknown) was last checked and is maintained by the professor
admin service; general verification never touches it. `verified_at` records the
last successful general verification.

### The three-write transaction

`record_verification(db, admin_user, target_type, target_id, status, method,
evidence_url, notes)` performs in **one transaction**:

1. load the target row with `SELECT ... FOR UPDATE`,
2. validate rules,
3. insert one `verification_history` row with exactly one target column set,
4. update `verification_status` on the record; set `verified_at = now` **only**
   when the new status is `verified` (other statuses leave `verified_at` as the
   time of the last successful verification),
5. write an `admin_audit_log` row via `record_audit` (`action="verify"`,
   `entity_type=target_type`).

It commits once. Any failure rolls back all three writes (tested by making the
audit helper raise after the history insert).

### Row locking

`SELECT ... FOR UPDATE` takes a row-level lock held until the transaction ends.
Two concurrent verifications for the same record therefore serialize: the
second waits for the first to commit, then reads the updated row and appends
the next history event, so the cached columns always match the latest history
event. Without the lock both could read the same old state and one update/audit
pair could be lost or the history order could diverge from the record state.
SQLite silently ignores `FOR UPDATE` and has no row-level locks, which is why
the test suite runs on Postgres.

### Rules and who can set which status

- `verified` requires a valid `http`/`https` `evidence_url`.
- `rejected` and `needs_recheck` require `notes`.
- `unverified` may be set manually, but requires `notes` (422
  `notes_required` otherwise) so every manual state change records a reason.
- `stale` is **system-only**: manual requests are rejected with 422
  (`stale_manual_forbidden`). The service supports `method="automated"` with
  `verified_by = NULL` for the future scheduled job; the HTTP API accepts only
  manual events (the request schema has `extra="forbid"` and no `method` field).
- Manual events record `verified_by = admin_user.id`; automated events record
  `verified_by = NULL`.
- For `funding_opportunity` and `funding_cycle`, a `verified` status requires
  the record to have `source_url`, otherwise 409 `verification_blocked` naming
  the field. Rejecting/rechecking a record without `source_url` is allowed.
- Unknown target ids return 404. Archived/deactivated records can still be
  verified or rejected; lifecycle state is not a verification prerequisite.

### Admin endpoints

- `POST /api/v1/admin/verifications` — body `target_type`, `target_id`,
  `status`, optional `evidence_url`, optional `notes`; returns the history row
  plus the resulting `verification_status` and `verified_at` of the record.
- `GET /api/v1/admin/verifications` — filters `target_type`, `target_id`,
  `status`, `verified_by`; newest first; standard `{items, total, limit,
  offset}`.
- `GET /api/v1/admin/verification-queue` — records in `unverified`,
  `needs_recheck`, or `stale`, oldest first, with `target_type`, `id`,
  `display_name`, `verification_status`, `verified_at`, and `age_days`; filters
  `target_type`, `status`; paginated.

All are under the existing router-level admin gate. The route-enumeration test
covers the new routes (401 anonymous, 403 non-admin).

### Replay and consistency check

`reconstruct_state(db, target_type, target_id)` replays history ordered by
`(verified_at, created_at, id)` using the same rule as the cache: status is the
last event's status; `verified_at` is the latest `verified` event's timestamp.
A target with no history reconstructs to `(unverified, None)`.

`find_inconsistencies(db)` reports two separate categories:

1. **unexplained state** — a target with a non-default cached state
   (`verification_status != unverified` or `verified_at IS NOT NULL`) and
   **zero** history rows. A default-state target with no history is normal and
   not reported.
2. **mismatch** — a target that has history whose cached `verification_status`
   or `verified_at` differs from the replayed state.

Skipping records without history would hide the main bypass case: changing a
record's verification columns directly (for example through manual SQL) without
writing a history row. The replayed state for zero history rows is
`(unverified, None)`, so any non-default cache is unexplained.

`python -m app.cli check-verification` prints each category separately and
exits non-zero if either exists. The check exists because the record columns are
a cache of the latest history event; if a bug, manual SQL edit, or partial write
ever makes them diverge, this command detects it.

### Publish gate

`POST /api/v1/admin/funding-opportunities/{id}/publish` requires:

- `verification_status == verified`,
- `verified_at` set,
- `source_url` set,
- for `supervisor_funded_position`, at least one linked professor.

Failures return 409 `publish_blocked` listing every failing condition in the
message and `details.failed_conditions` / `details.missing_fields`. The service
checks before the database CHECK so it can name each field; the database CHECK
(`published` requires `source_url` and `verified_at`) remains the backstop.

## Open decision for M4 (do not build yet)

**What happens to an already-published opportunity that later becomes
`rejected`, `needs_recheck`, or `stale`?** Options: automatically remove it
from public search, keep it listed with a warning badge, or transition it back
to draft/archived. This batch does not change publication status when
verification changes; decide this in M4 before public search endpoints are
built.

## Consequences

- Verification changes are atomic and auditable; concurrent verifications
  serialize via row locking.
- Cached columns can drift only through bugs/manual SQL; `check-verification`
  detects drift for records with history and flags unexplained non-default
  state for records without history.
- Manual stale is forbidden; scheduled automation can use the service layer
  later.
- Manual `unverified` events require notes, like rejections and rechecks.
