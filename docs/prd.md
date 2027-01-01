# PRD-GFDP-002: Funded Position & Scholarship Discovery Backend

**Product Requirements Document: Focused Rebuild Specification**

| | |
|---|---|
| **Project** | Graduate Funding Discovery Platform (focused rebuild) |
| **Version** | 2.0, supersedes PRD-GFDP-001 for execution purposes |
| **Status** | Approved for build |
| **Owner** | Osemen Esezobor |
| **Primary objective** | Junior to intermediate backend engineering growth via a real, personally-motivated domain |
| **Secondary objective** | Solve a real problem (finding funded postgraduate positions and scholarships) for a small initial user set |
| **Initial scope** | Canada, Master's and PhD, funding opportunities + professors advertising funded positions |
| **Explicitly dropped from scope** | Programme discovery (deferred indefinitely) |

---

## 1. What Changed From v1 and Why

PRD-GFDP-001 described a comprehensive product. It was well-designed but stalled on a problem that is not a backend engineering problem: legal and operational access to university data at scale. That ambiguity created a risk that the project would consume months on robots.txt reviews and permission emails while producing little engineering growth.

v2.0 resolves this by making three structural changes:

1. **The primary success criterion is engineering growth, not catalogue coverage.** The system's quality, not its breadth, is what gets evaluated.
2. **Data sourcing is decoupled into a parallel, non-blocking track.** Engineering proceeds on a small, legally clean seed dataset. Sourcing progresses at low intensity in the background.
3. **Scope is narrowed to the two signals that are both personally meaningful and technically tractable:** (a) funding opportunities (scholarships, bursaries, grants, studentships, tuition waivers), and (b) professors explicitly advertising funded positions (lab pages, department pages, academic job boards). Programme discovery is removed.

The result is a smaller product with a richer backend surface area per unit of scope: multi-source ingestion, change detection, verification workflows, LLM-assisted classification, notifications, scheduled jobs, and real user-facing features, all without the legal quagmire that dominated v1.

## 2. Problem Statement

### 2.1 The user problem (facet A, product)

Prospective postgraduate students, particularly international ones, cannot easily answer two questions:

- **"Which scholarships and funding opportunities can I actually apply to?"** Eligibility rules for international students are scattered across government portals, university award databases, and departmental pages, and most federal awards are domestic-only.
- **"Which professors are currently recruiting funded students?"** This information lives informally on lab pages, department news pages, and academic job boards, and is rarely aggregated.

Existing aggregators optimise for volume, not eligibility accuracy, and do not track professor recruitment signals at all.

### 2.2 The builder problem (facet B, engineering)

You are the primary user of this project's engineering output. The goal is to develop and demonstrate intermediate-level backend engineering competence across:

- Relational data modelling with real lifecycle and integrity constraints
- Authentication, authorisation, and session lifecycle
- API design, versioning, and contract discipline
- Full-text search and filtering at non-trivial scale
- Background job processing, scheduling, retries, idempotency
- Multi-source data ingestion with change detection and normalisation
- Verification and audit workflows
- Deployment, observability, migrations, backups, and operational judgment
- Testing strategy across unit, integration, and pipeline levels

The project succeeds if, at the end, you can defend every one of those areas in an interview and point to working code and operational evidence.

### 2.3 Why this domain

It is a real problem you personally face. Motivation is a genuine engineering resource: projects abandoned because the domain was boring do not teach anything. The domain is also rich enough (heterogeneous sources, eligibility rules, lifecycle states, uncertainty) that the backend is not trivial.

## 3. Objectives and Success Criteria

### 3.1 Engineering objectives (primary)

| # | Objective | Evidence of completion |
|---|---|---|
| E1 | Production-grade auth | Email verification, JWT access/refresh, rotation and revocation, password reset, tests for every path |
| E2 | Disciplined data modelling | Full schema with migrations, FKs with deliberate RESTRICT / NO ACTION, check constraints, indexes justified in a design doc |
| E3 | Real API contract | OpenAPI spec maintained in repo, versioned under `/api/v1`, consistent error envelope, pagination, filtering |
| E4 | Search | Postgres FTS + pg_trgm, ranked results, filter combinations, query plan reviewed and indexed |
| E5 | Background processing | Celery + Redis; scheduled ingestion, retries with backoff, idempotent jobs, dead-letter handling, monitoring |
| E6 | Ingestion pipeline | Adapter abstraction, content hashing, change detection, source traceability, failed-run handling, at least two live sources |
| E7 | Verification workflow | Audit trail, reviewer attribution, current-state derivation, admin-only transitions |
| E8 | Notifications | In-app notifications + one scheduled email digest, user timezone-aware, deduplicated delivery |
| E9 | Infrastructure | Dockerised, CI green on main, staging and production environments, secrets management, structured logs, error tracking, automated backups, documented rollback |
| E10 | Operated in production | Live for 3 months or more with real (even if few) users; 10 or more real bugs diagnosed and fixed; one non-trivial migration executed without downtime |

### 3.2 Product objectives (secondary)

| # | Objective | Target |
|---|---|---|
| P1 | Seed catalogue exists | 100 or more funding opportunities and 50 or more professors with recruitment signals, all verified |
| P2 | International eligibility is explicit | Every opportunity carries yes / no / unknown; no opportunity defaults to yes |
| P3 | Traceability | 100% of records display an official source URL and `verified_at` date |
| P4 | Discovery works | A user can filter by eligibility, funding type, province, and deadline and get correct results |
| P5 | Retention signal | 20% or more of registered users return within 14 days |

P-objectives are not blockers for E-objectives. If sourcing stalls, E-objectives still complete against the seed dataset.

## 4. Scope

### 4.1 In scope

| Area | Included |
|---|---|
| Funding opportunity catalogue | Scholarships, bursaries, grants, studentships, tuition waivers, supervisor-funded positions, RA/TA-based packages |
| Professor recruitment signals | Explicitly advertised funded positions on lab/department pages, academic job boards |
| Search and filtering | By funding type, eligibility, province, university, deadline, keywords |
| Saved items | Save funding opportunities and professors |
| Applications | Track applications linked to funding cycles (no programme linkage) |
| Outreach tracking | Manual record of professor contact |
| Notifications | In-app + one scheduled email digest |
| Ingestion | Adapter-based pipeline for approved sources |
| Verification | Admin workflow with audit trail |
| Admin tooling | Internal curation UI or CLI |

### 4.2 Out of scope (binding)

- Programme discovery and programme catalogue
- Countries other than Canada
- Automated email or LinkedIn messaging to professors
- University self-service accounts
- Mobile applications
- Recommendations / ML ranking beyond simple relevance ordering
- Paid tiers or monetisation
- Scraping of sources without recorded permission status
- Any feature not traceable to an E- or P-objective above

Additions require a written trade-off against an objective and must not delay E1 to E10.

## 5. Users

### 5.1 Product users (small, initially)

- **Primary:** You and a small cohort of 5 to 15 fellow applicants.
- **Secondary (post-launch):** Prospective international postgraduate students in Canada, reached via targeted communities (Reddit, Discord, X).

Real users matter for E10. Even five engaged users provide the operational feedback that converts engineering exercises into judgment.

### 5.2 Engineering user

You. Every architectural decision should be explainable to a senior engineer in a design review.

## 6. Functional Requirements

### 6.1 Authentication and Users

- **FR-A1:** Email + password registration with email verification (token-based, expiring).
- **FR-A2:** JWT access tokens (short-lived) + refresh tokens (rotating, revocable, stored hashed).
- **FR-A3:** Password reset via email token.
- **FR-A4:** User model: `full_name`, `email` (unique), `password_hash`, `email_verified`, `is_active`, `is_admin`, timestamps.
- **FR-A5:** Admin role gates verification and ingestion endpoints.

*Acceptance:* Every auth path has integration tests; refresh token replay is rejected; expired verification tokens are rejected with a clear error.

### 6.2 Funding Opportunities

- **FR-F1:** CRUD for funding opportunities (admin only for create/update; public read for published records).
- **FR-F2:** Fields: name, description, provider, funding type, coverage, amount + currency, eligible degree levels, eligible nationalities, international eligibility (yes/no/unknown), application requirements, official URL, source URL, `verified_at`.
- **FR-F3:** Funding types enum: `scholarship`, `bursary`, `grant`, `studentship`, `tuition_waiver`, `ra_ship`, `ta_ship`, `supervisor_funded_position`, `departmental_package`, `other`.
- **FR-F4:** Each opportunity has one or more funding cycles (open, closed, unknown) with deadlines.
- **FR-F5:** Opportunities are linked to one or more universities.

*Acceptance:* No opportunity can be published without `source_url` and `verified_at`. The API rejects any attempt to default `international_eligibility` to yes.

### 6.3 Professors and Recruitment Signals

- **FR-P1:** Professor records: name, public email (optional), affiliations (many), department, position, bio, research areas (many), official profile URL.
- **FR-P2:** Recruitment status: `explicitly_recruiting`, `not_recruiting`, `unknown`. Default `unknown`.
- **FR-P3:** Advertised funded positions are modelled as funding opportunities of type `supervisor_funded_position`, linked to a professor. This keeps one funding entity and one search surface.
- **FR-P4:** Each advertised position carries its own `verified_at` and `source_url`; a stale position is flagged and excluded from default listings after a configurable window (default 60 days).

*Acceptance:* A professor with `recruitment_status = explicitly_recruiting` must have at least one linked advertised position with a source URL, or the status reverts to `unknown` on save.

### 6.4 Search and Discovery

- **FR-S1:** Public, unauthenticated search across funding opportunities and advertised positions.
- **FR-S2:** Filters: funding type, international eligibility, degree level, province, university, deadline window, keywords.
- **FR-S3:** Postgres FTS with pg_trgm fallback for partial matches; results ranked by relevance then recency of verification.
- **FR-S4:** Pagination (cursor-based) and total counts.

*Acceptance:* `EXPLAIN ANALYZE` for the top three filter combinations documented in the repo; p95 query time under 150 ms at seed-data volume.

### 6.5 Saved Items

- **FR-SV1:** Authenticated users save/unsave funding opportunities and professors.
- **FR-SV2:** Unauthenticated save attempts prompt signup and return to the item.
- **FR-SV3:** Deleting a funding cycle must not break a saved item: RESTRICT on saved to opportunity; cycles are soft-closed, never deleted.

*Acceptance:* Integration test proves saved items survive cycle closure.

### 6.6 Applications

- **FR-AP1:** Authenticated users create applications linked to a funding cycle (not a programme).
- **FR-AP2:** Fields: status (`draft`, `submitted`, `interview`, `offer`, `rejected`, `withdrawn`), deadlines, `submitted_at`, `decision_at`, notes.
- **FR-AP3:** Database enforces one cycle per application via FK; cycle deletion is prohibited (RESTRICT).

*Acceptance:* Application history remains readable after the linked cycle closes.

### 6.7 Outreach

- **FR-O1:** Users record professor outreach: professor, channel, subject, summary, `sent_at`, `response_received`, `follow_up_at`, notes.
- **FR-O2:** Manual only. No automated sending.

*Acceptance:* Outreach records are scoped strictly to the owning user; cross-user access returns 404, not 403.

### 6.8 Notifications and Email

- **FR-N1:** In-app notifications on application status changes and new matches to saved searches.
- **FR-N2:** One scheduled email digest per user per day (configurable time, timezone-aware, default Africa/Lagos 07:00).
- **FR-N3:** Digest deduplicates unchanged opportunities; meaningful updates may resend.
- **FR-N4:** Users can disable email notifications.

*Acceptance:* Digest job is idempotent; running it twice for the same window sends once; deliveries recorded in `email_deliveries` / `email_delivery_items`.

### 6.9 Ingestion

- **FR-I1:** `data_sources` registry with fields including `access_method`, `permission_status`, `robots_checked_at`, `terms_url`, `reviewed_at`, `review_due_at`, stored in a JSONB `configuration` column initially.
- **FR-I2:** Adapter abstraction with at least these types: `json_api`, `rss_feed`, `generic_html`.
- **FR-I3:** `ingestion_runs` records status, counts (found/created/updated/failed), errors, timing.
- **FR-I4:** `source_records` maps external records to canonical records with `content_hash` and `last_observed_at`.
- **FR-I5:** Scheduled jobs per source, respecting per-source frequency and rate limits.
- **FR-I6:** No source may be ingested unless `permission_status = approved`.

*Acceptance:* At least two sources operating end-to-end (recommended initial pair: OpenAlex funders/awards API and one RSS or structured-document source). A source with `permission_status = conditional` must be rejected by the scheduler.

### 6.10 Verification

- **FR-V1:** `verification_history` records every verification event: entity, reviewer, method, evidence URL, notes, timestamp, resulting state.
- **FR-V2:** Current verification state derived from latest event or maintained in an explicit field (recommendation: explicit `verification_status` + `verified_at` on the entity, with history for audit).
- **FR-V3:** Stale records (over 30 days since verification, configurable) are flagged in the UI and deprioritised in search.

*Acceptance:* Admin can reconstruct the full verification history of any record.

### 6.11 Admin

- **FR-AD1:** Admin-only endpoints for CRUD on funding opportunities, professors, advertised positions, sources, and verification.
- **FR-AD2:** Admin actions logged.
- **FR-AD3:** Manual registration path remains available for any source.

*Acceptance:* A curator can add a fully verified opportunity in under 5 minutes via the admin interface.

## 7. Data Model

### 7.1 Kept from v1

- `users`, `user_preferences`, `notification_preferences`, `email_tokens`, `refresh_tokens`
- `universities`
- `professors`, `professor_affiliations`, `research_areas`, `professor_research_areas`
- `funding_opportunities`, `funding_cycles`, `funding_cycle_universities`
- `verification_history`
- `saved_funding_opportunities`, `saved_professors`
- `applications` (now linked to `funding_cycles` only)
- `outreach_records`
- `data_sources`, `source_universities`, `ingestion_runs`, `source_records`
- `notifications`, `email_deliveries`, `email_delivery_items`

### 7.2 Added in v2

- `funding_opportunity_professors`: join table linking supervisor-funded positions to professors.
- `professors.recruitment_status` enum (`explicitly_recruiting`, `not_recruiting`, `unknown`) and `recruitment_verified_at`.
- `data_sources.permission_status` enum (`approved`, `conditional`, `denied`, `unreviewed`) and `reviewed_at`, `review_due_at` (either as columns or inside `configuration` JSONB: pick one, document it).

### 7.3 Deferred indefinitely

- `programmes`, `programme_admission_cycles`, `programme_professors`, `funding_cycle_programmes`, `saved_programmes`.
- Applications no longer reference programme admission cycles; the check constraint from v1 is simplified accordingly.

### 7.4 Integrity rules (carried forward)

- User-linked catalogue references use RESTRICT or NO ACTION.
- Funding cycles are closed, never hard-deleted.
- Canonical records referenced by users are never deleted.
- Raw ingestion payloads may be pruned after a retention window; canonical data may not.

**Deliverable:** a DBML file and a short design doc explaining every constraint and index choice. This document is itself part of the E2 evidence.

## 8. Data Sourcing Strategy (Two-Track)

### 8.1 Track A: Engineering (never blocked)

The system is built and demonstrated against a seed dataset:

- **Hand-curated:** 100 to 150 funding opportunities and 50+ professor recruitment signals, entered via admin in batches over 2 to 3 weekends.
- **OpenAlex:** `/funders` and `/awards` endpoints (CC0), used to populate funder metadata and test the `json_api` adapter.
- **One additional clean source:** an RSS feed (e.g., a university news feed announcing awards) or a government open dataset with a clear reuse licence.

This dataset is sufficient to build, test, demo, and operate every feature.

### 8.2 Track B: Sourcing (parallel, non-blocking, low intensity)

Runs in the background, time-boxed to a few hours per week:

1. Maintain the source registry with `permission_status` and review dates.
2. Send permission enquiries to universities whose terms are unclear. Record outcomes.
3. Evaluate aggregators' terms for discovery-only use.
4. Explore one partnership conversation at a time.

**Rule:** sourcing findings do not change engineering priorities. A source moving from conditional to approved is an opportunity to add an adapter; a source moving to denied is a documentation entry, not a setback.

### 8.3 The professor-recruitment signal, specifically

This is the narrower and more tractable half of the product. Initial approach:

- Curated list of lab and department pages (start with 20 to 30).
- Periodic fetch (weekly) of each page.
- Content hashing to detect change; keyword + LLM classification to detect recruitment language ("recruiting", "funded position", "openings", "we are hiring", "available immediately").
- Human confirmation before publishing a `supervisor_funded_position` record.
- This pipeline is a legitimate showcase of E5 + E6 and is fully within your control.

## 9. Architecture and Tech Stack

| Component | Technology | Note |
|---|---|---|
| Frontend | Next.js + TypeScript | Thin admin + public UI |
| Backend | FastAPI + Python | Modular monolith |
| Database | PostgreSQL | Primary source of truth |
| ORM / migrations | SQLAlchemy 2.0 + Alembic | |
| Validation | Pydantic | |
| Testing | Pytest (+ factory-boy or similar) | |
| Containers | Docker + docker-compose | |
| API docs | OpenAPI 3.1, Swagger UI | Contract in repo |
| Search | Postgres FTS + pg_trgm | |
| Background jobs | Celery + Redis | Adopted for MVP (needed for E5, E6, N2) |
| Observability | Structured logging + Sentry + Prometheus (basic) | Adopted for E9 |
| CI/CD | GitHub Actions | Lint, type-check, tests, image build |
| Environments | dev, staging, prod | Managed Postgres in staging/prod |

**Architecture style:** modular monolith with modules for auth, users, funding, professors, search, saved, applications, outreach, ingestion, verification, notifications, admin. Module boundaries documented in a short architecture note.

## 10. Non-Functional Requirements

- **Performance:** p95 read endpoints under 300 ms at seed + 10x volume; p95 search under 150 ms.
- **Availability:** production target 99% during the operating period; maintenance windows documented.
- **Security:** OWASP Top 10 addressed; secrets in a manager, never in the repo; dependency scanning in CI.
- **Data protection:** least-privilege DB users; encrypted backups; documented recovery drill performed once.
- **Accessibility:** WCAG 2.1 AA for core public flows.
- **Documentation:** README, architecture note, runbook, ADR folder (at least 5 ADRs by end of project).

## 11. Milestones

Each milestone is defined by engineering competency achieved, not by feature count. All milestones are completable with the seed dataset.

### M1: Foundation (Weeks 1 to 3)

- Repo, Docker, CI, linting, pre-commit.
- Postgres via docker-compose; Alembic initialised.
- FastAPI skeleton with modular layout; settings management; structured logging.
- First ADR: "Modular monolith and module boundaries."

*Done when:* CI green; app boots in dev; first migration runs.

### M2: Auth and Users (Weeks 4 to 6)

- E1 complete: registration, verification, login, refresh rotation, password reset, admin role.
- Integration tests for every auth path.
- Second ADR: "Refresh-token strategy."

*Done when:* auth integration suite passes; replay and expiry cases covered.

### M3: Core Domain and Admin (Weeks 7 to 10)

- Universities, funding opportunities, cycles, professors, advertised positions.
- Migrations, constraints, indexes; DBML and design doc updated.
- Admin CRUD endpoints + minimal admin UI.
- Seed batch 1: 50 opportunities.

*Done when:* E2, E3 substantially complete; a curator can create a verified record end-to-end.

### M4: Public Discovery (Weeks 11 to 13)

- Public search with FTS + pg_trgm; filters; pagination; detail pages.
- Query plans documented.

*Done when:* E4 complete; performance targets met at seed volume.

### M5: User Features (Weeks 14 to 16)

- Saved items, applications, outreach.
- Ownership enforcement tests.

*Done when:* user flows work; cross-user access tests pass.

### M6: Ingestion and Background Processing (Weeks 17 to 21)

- Celery + Redis; scheduler; retries with backoff; idempotency tests.
- Adapters: `json_api` (OpenAlex) + one more.
- `ingestion_runs`, `source_records`, content hashing, change detection.
- Scheduler refuses non-approved sources.

*Done when:* E5 and E6 complete; at least one live source updating automatically.

### M7: Verification and Notifications (Weeks 22 to 25)

- Verification workflow with audit trail; stale-record flagging.
- In-app notifications.
- Daily email digest, idempotent, timezone-aware.

*Done when:* E7 and E8 complete.

### M8: Deployment and Operations (Weeks 26 to 28)

- Staging + production environments; managed Postgres; secrets; backups.
- Sentry; basic dashboards.
- Runbook; one backup-restore drill completed.

*Done when:* E9 complete; the system is live.

### M9: Operate (Months 8 to 10, ongoing)

- Invite 5 to 15 users.
- Fix real bugs; run migrations; tune performance.
- One non-trivial schema migration executed in production.
- Write retrospective and update ADRs.

*Done when:* E10 complete; you can narrate three production incidents and how you resolved them.

### Milestone discipline

- No milestone starts before the previous one's "done when" is met.
- If a milestone slips more than two weeks, cut scope, not quality: reduce seed data, defer a feature to a later milestone, never skip tests or documentation.

## 12. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Sourcing anxiety re-enters and stalls engineering | High | High | Track A/B separation is a hard rule; sourcing capped at a few hours per week |
| Scope creep back toward programme discovery | High | High | Section 4.2 is binding; any addition requires an E- or P-objective and a written trade-off |
| Ingestion pipeline consumes disproportionate time | Medium | Medium | Time-box M6; two adapters, not ten; seed data always available as fallback |
| Motivation declines once novelty fades | Medium | High | Operate with real users; publish a short blog series; contribute one small PR/month to an open-source project in parallel |
| Deployment/ops is intimidating | Medium | Medium | M8 is scoped to one managed provider; runbook is written before deployment, not after |
| Burnout | Medium | High | Milestones are sized for a working engineer; no milestone requires full-time effort |

## 13. Definition of Done: "Intermediate Portfolio"

The project is complete for its primary purpose when all of the following are true:

1. E1 to E10 are evidenced in the repo and in the running system.
2. Production has been live for 3 months or more with 5 or more real users.
3. You have personally resolved 10 or more production issues and can describe root cause and fix for each.
4. At least 5 ADRs exist and are coherent.
5. Architecture and trade-off write-up exists (README + one long-form post).
6. Test suite is meaningful: auth, ownership, ingestion idempotency, and one migration path are covered by integration tests; overall coverage is a recorded, defensible number.
7. A senior engineer reviewing the repo would say "this is a well-run small backend" without qualification.

Note carefully: catalogue size is not in the definition of done. Coverage was never the learning objective.

## 14. Open Questions

1. Explicit verification state: column on entity, derived from history, or both? (Recommendation: both, with the column as the fast-read truth and history as audit.)
2. Which provider for staging/production Postgres and Redis? (Recommendation: one managed provider to reduce ops surface.)
3. Admin UI: Next.js pages, or a lighter tool (SQLAdmin, Django-admin-style) to save time? (Recommendation: lightweight tool, invest the saved time in ingestion.)
4. LLM classification for recruitment signals: local open-weight model, or a hosted API with a budget cap? (Recommendation: hosted API with strict caps for MVP; swap later.)
5. Which second ingestion source besides OpenAlex? (Recommendation: an RSS feed you have confirmed is reusable.)

## 15. Appendix A: What Was Cut and Why

| From v1 | Status | Reason |
|---|---|---|
| Programme catalogue | Deferred indefinitely | Dominated sourcing risk; low marginal engineering learning |
| Multi-country support | Deferred | Not needed to demonstrate architecture |
| Professor discovery beyond recruitment signals | Deferred | Broader sourcing problem; recruitment signals are the tractable subset |
| Automated messaging to professors | Out of scope | Ethical/legal and not engineering growth |
| Microservice refactor | Not planned | Modular monolith is the right teaching vehicle |
| Full email digest system with multiple channels | Reduced to one daily digest | Same engineering learning, less surface area |
| Monetisation | Out of scope | A distraction from the primary objective |

## 16. One-Sentence Summary

A focused, production-grade backend for discovering scholarships and professor-advertised funded positions in Canada, built primarily as a vehicle for evidenced junior-to-intermediate backend engineering growth, with data sourcing deliberately decoupled from engineering progress and catalogue size explicitly excluded from the definition of done.

---

## Appendix B: Amendments Log (added during the build)

This log records decisions made after v2.0 was approved. The sections above are unchanged. Where an amendment conflicts with the text above, the amendment applies.

| # | Date | Amendment |
|---|---|---|
| A1 | 2026-12 | **Verification state (resolves Open Question 1):** the current state lives on each record (`verification_status`: `unverified`, `verified`, `needs_recheck`, `rejected`, `stale`; default `unverified`; plus `verified_at`), and `verification_history` is the append-only audit trail. Both are updated together in one transaction. |
| A2 | 2026-12 | **Verification targets:** `verification_history` can reference a funding cycle, a funding opportunity, or a professor, enforced by a CHECK that exactly one target is set. |
| A3 | 2026-12 | **Reviewer attribution:** `verified_by` is nullable (set to NULL if the user is deleted, and for automated checks), and `verification_method` is `manual` or `automated`. |
| A4 | 2026-12 | **Source permission (resolves the choice in 7.2):** `permission_status`, `terms_url`, `permission_notes`, `robots_checked_at`, `reviewed_at` and `review_due_at` are real columns on `data_sources`, not JSONB, so the scheduler can filter on them. |
| A5 | 2026-12 | **Admin audit log (FR-AD2):** a new `admin_audit_log` table records who changed what. Its `entity_id` deliberately has no foreign key so entries outlive the records. |
| A6 | 2026-12 | **Admin interface (resolves Open Question 3 for now):** API only, used through Swagger (`/docs`). No admin UI in M3. |
| A7 | 2026-12 | **Deferred constraint:** the "one application per user per cycle" unique constraint moves to M5.2, when the `applications` table is created. |
| A8 | 2026-12 | **Seed data (M3.10):** entered by a script that goes through the same service layer as the admin API, so every business rule and the verification step still apply. Every record must come from a real official source. |
| A9 | 2026-12 | **No hard deletes:** universities are deactivated (`is_active`), opportunities are archived, cycles are closed. |
| A10 | 2026-12 | **Test database:** integration tests run against a real PostgreSQL database (locally and in CI), not SQLite. |
| A11 | 2027-01 | **Publish requires verification:** `publish_opportunity` requires `verification_status = verified`, in addition to `verified_at` and `source_url` (and a linked professor for `supervisor_funded_position`). Rejected, needs-recheck, stale, and unverified records cannot be published. |
| A12 | 2027-01 | **Consistency check flags unexplained state:** `check-verification` reports two separate categories and exits non-zero if either exists: `unexplained state` (a record with non-default `verification_status` or non-null `verified_at` and zero `verification_history` rows) and `mismatch` (cached state differs from replayed history). Manual `unverified` events require notes. |
| A13 | 2027-01 | **Seed tooling through the service layer:** the seed importer validates CSV batches (default dry run) and writes only through the existing service functions for universities, opportunities, cycles, verification, and publishing; it never uses raw SQL or writes verification columns directly. Runs are idempotent and audited, refuse `example-` rows and `seed/templates/`, verify only recently human-checked rows (`checked_on` within 7 days), and publish only through the verification gate. |