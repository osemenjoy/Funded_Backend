# ADR-002: Refresh token strategy

**Status:** Accepted
**Date:** 2026-12-26

## Context

The API needs stateless authentication for a browser frontend. Access tokens are
short-lived JWTs (JSON Web Tokens) so requests do not need a database lookup.
Users still need to stay logged in across days, and stolen credentials or tokens
must be containable. The authentication module (`app/modules/auth/`) already
implements the baseline flow; this ADR records the token design and the replay
protection added in milestone M2.

## Decision

### Two tokens

- **Access token:** a signed JWT sent as `Authorization: Bearer <token>` on API
  calls. It is short-lived (15 minutes, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`),
  signed with HS256 using `JWT_SECRET_KEY`, and carries `sub` (user UUID),
  `type: "access"`, `iat`, `exp`, and `iss` (`funded-api`). Being self-contained,
  it cannot be revoked before expiry.
- **Refresh token:** an opaque random string (48 bytes from
  `secrets.token_urlsafe(48)`) returned only by login and refresh endpoints. It
  is long-lived (30 days, `JWT_REFRESH_TOKEN_EXPIRE_DAYS`) and is only exchanged
  with `POST /api/v1/auth/refresh` for a new token pair.

Two tokens separate "is this request allowed right now" (cheap, short-lived
JWT) from "may this client stay logged in" (a database-backed, revocable grant).

### Refresh token storage: SHA-256 hash only

Only `sha256(raw_token)` is stored in `refresh_tokens.token_hash`; the raw value
is never persisted or logged. SHA-256 is appropriate here because the token
itself is high-entropy random data (48 bytes), not a human password: there is no
dictionary to brute-force, so a fast hash is sufficient and keeps lookups cheap.
Passwords still use Argon2id because they are low-entropy and guessable.

### Rotation

Every successful refresh revokes the presented token (`revoked_at = now`) and
issues a new access + refresh pair in the same transaction. A token can be used
once. The presented row is read with `SELECT ... FOR UPDATE` to reduce
concurrent double-use races.

### Families and replay detection

Each login starts a **family**: a new random `family_id` (UUID) is stored on the
refresh token. Each rotation gives the new token the same `family_id` as the
token it replaces (`app/modules/auth/models.py` `RefreshToken.family_id`,
`service.py` `_issue_tokens`).

If a presented token exists in the database and already has `revoked_at` set,
it is a **replay**: the client (or an attacker) presented an already-used token.
The server then revokes every still-unrevoked token sharing that `family_id`
(`repository.revoke_refresh_token_family`), commits that change, and only then
returns `401`. The commit happens before the 401 so transaction rollback on the
error path cannot silently undo the revocation.

- A token that is expired but never revoked returns `401` without revoking its
  family (expiry is normal, not evidence of theft).
- Other login families for the same user are unaffected by one family's replay.

### Logout and password reset

- `POST /api/v1/auth/logout` revokes the presented refresh token. Because the
  token now has `revoked_at` set, presenting it again is treated as replay and
  revokes its family. Logout does not revoke access tokens (see trade-offs).
- Password reset (`POST /api/v1/auth/reset-password`) consumes the single-use,
  expiring reset token and revokes **all** active refresh tokens for that user,
  ending every session. Reusing a reset token is rejected because lookups
  require `used_at IS NULL`.

### Cleanup

`service.cleanup_expired_tokens` → `repository.delete_expired_tokens` deletes
rows from `refresh_tokens` and `email_tokens` whose `expires_at` is older than a
retention window (default 7 days after expiry, configured by
`TOKEN_CLEANUP_RETENTION_DAYS`).

**Revoked-but-not-yet-expired refresh tokens are deliberately kept.** Replay
detection works by finding a revoked row for a replayed token; deleting that row
early would make a replay look like an unknown token (plain 401) and would stop
the server from revoking the rest of the family. Only rows past their expiry
(plus the retention buffer) are removed.

### Known trade-offs

- **Access tokens cannot be revoked before their 15 minutes.** During that
  window a revoked session can still call protected endpoints. The window is
  kept short to bound this.
- **Simultaneous refreshes look like replay.** If the frontend sends two refresh
  requests at once, the second sees an already-revoked token and kills the whole
  family, logging the user out. The frontend must serialize refresh calls: one
  refresh at a time (for example a single in-flight promise that other callers
  await).
- **Concurrent-request race:** row locking reduces, but cannot fully eliminate,
  the race between two simultaneous server-side requests.

### Deferred known gaps

- Rate limiting on login, forgot-password, and resend-verification endpoints.
- Scheduled cleanup job: cleanup functions exist and are tested, but nothing
  calls them periodically yet. Scheduling comes in M6 with Celery
  (`TODO(M6)` in `service.py`).
- Generic response on duplicate registration (`400 Email already registered`
  currently reveals that an email exists).

### Open decisions

- **Where the frontend stores the refresh token:** undecided. Recommendation:
  an `httpOnly` cookie set by Next.js server code (inaccessible to JavaScript,
  reduces XSS theft risk), rather than `localStorage`. To be decided when the
  frontend auth integration is built.
- **Rate limiting:** deferred to a later milestone (see known gaps).
