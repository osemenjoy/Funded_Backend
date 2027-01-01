# API Endpoints

All admin endpoints require `Authorization: Bearer <access token>` for a user
with `is_admin = true`. Errors use:

```json
{"error": {"code": "string", "message": "string", "details": "optional"}}
```

List endpoints return `{items, total, limit, offset}` (`limit` default 25, max
100).

## Admin: Universities

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/admin/universities` | List (filters: `q`, `province`, `is_active`) |
| POST | `/api/v1/admin/universities` | Create (server generates unique slug if omitted; Canadian province code validation) |
| GET | `/api/v1/admin/universities/{university_id}` | Get one |
| PATCH | `/api/v1/admin/universities/{university_id}` | Partial update |
| POST | `/api/v1/admin/universities/{university_id}/deactivate` | Soft deactivate (`is_active = false`) |
| POST | `/api/v1/admin/universities/{university_id}/activate` | Reactivate (`is_active = true`) |

## Admin: Funding opportunities and cycles

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/admin/funding-opportunities` | List (filters: `q`, `funding_type`, `status`, `verification_status`, `international_eligibility`) |
| POST | `/api/v1/admin/funding-opportunities` | Create as `draft` with `verification_status = unverified` |
| GET | `/api/v1/admin/funding-opportunities/{opportunity_id}` | Get one with cycles, linked universities, linked professors |
| PATCH | `/api/v1/admin/funding-opportunities/{opportunity_id}` | Partial update (including `professor_ids` for supervisor-funded positions) |
| POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/publish` | Publish (requires `verification_status = verified`, `source_url`, `verified_at`, and linked professor when supervisor-funded) |
| POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/archive` | Archive |
| GET | `/api/v1/admin/funding-opportunities/{opportunity_id}/cycles` | List cycles for an opportunity |
| POST | `/api/v1/admin/funding-opportunities/{opportunity_id}/cycles` | Create cycle (links `university_ids`) |
| PATCH | `/api/v1/admin/funding-cycles/{cycle_id}` | Partial update (replaces `university_ids` when supplied) |
| POST | `/api/v1/admin/funding-cycles/{cycle_id}/close` | Close cycle (`status = closed`) |

## Admin: Professors

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/admin/professors` | List (filters: `q`, `university_id`, `research_area`, `recruitment_status`, `verification_status`) |
| POST | `/api/v1/admin/professors` | Create (optional `research_areas` names) |
| GET | `/api/v1/admin/professors/{professor_id}` | Get one with affiliations, research areas, advertised positions |
| PATCH | `/api/v1/admin/professors/{professor_id}` | Partial update (replaces `research_areas` when supplied; recruitment status rule applies) |
| POST | `/api/v1/admin/professors/{professor_id}/affiliations` | Add affiliation (one primary per professor) |
| PATCH | `/api/v1/admin/professors/{professor_id}/affiliations/{affiliation_id}` | Update affiliation |
| DELETE | `/api/v1/admin/professors/{professor_id}/affiliations/{affiliation_id}` | Remove affiliation |
| POST | `/api/v1/admin/professors/{professor_id}/positions/{opportunity_id}` | Link supervisor-funded position |
| DELETE | `/api/v1/admin/professors/{professor_id}/positions/{opportunity_id}` | Unlink position (auto-resets recruitment status if last sourced position) |

## Admin: Verifications

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/admin/verifications` | Record a manual verification (`target_type`, `target_id`, `status`, optional `evidence_url`, `notes`); returns history row + resulting record `verification_status`/`verified_at` |
| GET | `/api/v1/admin/verifications` | List history (filters: `target_type`, `target_id`, `status`, `verified_by`; newest first) |
| GET | `/api/v1/admin/verification-queue` | Records needing attention (`unverified`, `needs_recheck`, `stale`; oldest first; filters `target_type`, `status`) |

Publishing a funding opportunity now requires `verification_status = verified`,
`verified_at`, and `source_url` (plus a linked professor for
`supervisor_funded_position`).

## CLI

```bash
uv run python -m app.cli make-admin user@example.com
uv run python -m app.cli check-verification
```
