# M3.1 – M3.4 Core Domain Design Note (E2)

Source of truth: `docs/schema.dbml` and the M3 task instructions. The PRD v2.0 is
not present in this repository, so task instructions were used where they differ
from the DBML (see conflicts in the PR summary).

> **TODO (M5.2):** the "app unique cycle" rule for `applications`
> (`UNIQUE (user_id, funding_cycle_id)`) is NOT in this batch because the
> `applications` table is created with M5.2. Add the constraint to that
> migration when the table is introduced.

All constraint names come from the shared `MetaData` naming convention in
`app/core/db.py`: `pk_%(table_name)s`, `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`,
`uq_%(table_name)s_%(column_0_name)s`, `ck_%(table_name)s_%(constraint_name)s`,
`ix_%(column_0_label)s`. Enum-like columns use Python `StrEnum` + SQLAlchemy
`Enum(native_enum=False, create_constraint=True)`, stored as `varchar` with a
`CHECK` constraint (no native Postgres enum types). Every audit timestamp is
`timestamptz` with server default `now()`.

## users

| Name | Kind | Why it exists |
|---|---|---|
| `pk_users` (`id`) | Primary key | Stable user identity referenced by tokens, verification history, and audit rows. |
| `ix_users_email` (`email`, unique) | Unique index | Login and password-reset lookups must resolve exactly one account; also prevents duplicate registration races. |
| `ix_users_is_active_is_admin` (`is_active`, `is_admin`) | Composite index | Supports admin-gate and active-account filtering. |

## email_tokens

| Name | Kind | Why it exists |
|---|---|---|
| `pk_email_tokens` (`id`) | Primary key | Stable token row identity. |
| `fk_email_tokens_user_id_users` | FK `users.id` ON DELETE CASCADE | Deleting a user removes their outstanding email tokens. |
| `ix_email_tokens_user_id` | Index | Lookup tokens for a user. |
| `ix_email_tokens_token_hash` (unique) | Unique index | Token hashes are looked up directly and must be unique. |
| `ix_email_tokens_expires_at` | Index | Expiry cleanup and validation queries. |

## refresh_tokens

| Name | Kind | Why it exists |
|---|---|---|
| `pk_refresh_tokens` (`id`) | Primary key | Stable refresh-token row identity. |
| `fk_refresh_tokens_user_id_users` | FK `users.id` ON DELETE CASCADE | Deleting a user removes their refresh tokens. |
| `ix_refresh_tokens_user_id` | Index | List/revoke all sessions for a user. |
| `ix_refresh_tokens_family_id` | Index | Locate every token in a rotation family for replay revocation. |
| `ix_refresh_tokens_token_hash` (unique) | Unique index | Refresh tokens are looked up by hash and must be unique. |
| `ix_refresh_tokens_expires_at` | Index | Expiry cleanup and validation queries. |
| `ix_refresh_tokens_user_id_revoked_at` (`user_id`, `revoked_at`) | Composite index | Find active versus revoked sessions for a user. |

## universities

| Name | Kind | Why it exists |
|---|---|---|
| `pk_universities` (`id`) | Primary key | Stable UUID identity for catalogue rows and foreign keys. |
| `uq_universities_country` (`country`, `slug`) | Unique constraint | A university slug only needs to be unique inside its country; prevents duplicate catalogue entries. |
| `ix_universities_name` | Index | Supports name search/sort used by filters. |
| `ix_universities_province` | Index | Supports the MVP province filter (FR-S2). |

## professors

| Name | Kind | Why it exists |
|---|---|---|
| `pk_professors` (`id`) | Primary key | Stable UUID identity referenced by affiliations, research areas, and funding links. |
| `uq_professors_openalex_id` (`openalex_id`) | Unique constraint | Deduplicates professors imported from OpenAlex; nullable so manual-only professors are allowed. |
| `ck_professors_recruitment_status` | CHECK IN (`explicitly_recruiting`, `not_recruiting`, `unknown`) | Keeps recruitment state machine-safe; default `unknown`. |
| `ck_professors_verification_status` | CHECK IN (`unverified`, `verified`, `needs_recheck`, `rejected`, `stale`), NOT NULL default `unverified` | Keeps verification state constrained. `recruitment_verified_at` records when recruiting status was last checked; `verified_at` records general profile verification. |
| `ix_professors_full_name` | Index | Name search. |
| `ix_professors_email` | Index | Lookup/dedupe by email when present. |
| `ix_professors_recruitment_status` | Index | Filter by recruitment status. |
| `ix_professors_verification_status` | Index | Filter/review by verification status. |
| `ix_professors_verified_at` | Index | Sort/filter by last verification time. |

## professor_affiliations

| Name | Kind | Why it exists |
|---|---|---|
| `pk_professor_affiliations` (`id`) | Primary key | Stable affiliation identity. |
| `uq_professor_affiliations_professor_id` (`professor_id`, `university_id`) | Unique constraint | A professor cannot have duplicate affiliation rows for the same university. |
| `uq_professor_affiliations_one_primary` (`professor_id`) WHERE `is_primary = true` | Partial unique index | Guarantees at most one primary affiliation per professor while allowing many non-primary rows. |
| `ck_professor_affiliations_date_order` | CHECK `end_date IS NULL OR start_date IS NULL OR end_date >= start_date` | Prevents impossible date ranges when both dates are set. |
| `fk_professor_affiliations_professor_id_professors` | FK `professors.id` ON DELETE CASCADE | Deleting a professor removes only their affiliation rows. |
| `fk_professor_affiliations_university_id_universities` | FK `universities.id` ON DELETE RESTRICT | A university referenced by affiliations cannot be deleted out from under them (catalogue-to-catalogue protection). |
| `ix_professor_affiliations_professor_id` | Index | Fast lookup of a professor's affiliations. |
| `ix_professor_affiliations_university_id` | Index | Fast lookup of a university's affiliated professors. |

## research_areas

| Name | Kind | Why it exists |
|---|---|---|
| `pk_research_areas` (`id`) | Primary key | Stable UUID identity. |
| `uq_research_areas_name` (`name`) | Unique constraint | Canonical research-area names, prevents duplicates. |

## professor_research_areas

| Name | Kind | Why it exists |
|---|---|---|
| `pk_professor_research_areas` (`professor_id`, `research_area_id`) | Composite primary key | One link row per professor-area pair; also serves as the lookup index. |
| `fk_professor_research_areas_professor_id_professors` | FK ON DELETE CASCADE | Deleting a professor removes its association rows only. |
| `fk_professor_research_areas_research_area_id_research_areas` | FK ON DELETE CASCADE | Deleting a research area removes its association rows. |

## funding_opportunities

| Name | Kind | Why it exists |
|---|---|---|
| `pk_funding_opportunities` (`id`) | Primary key | Stable UUID identity referenced by cycles and professor links. |
| `ix_funding_opportunities_slug` (unique) | Unique index | URL-safe unique slug for each opportunity. |
| `ck_funding_opportunities_funding_type` | CHECK IN (10 funding types) | Rejects unknown funding types at the database boundary. |
| `ck_funding_opportunities_international_eligibility` | CHECK IN (`yes`, `no`, `unknown`), NOT NULL default `unknown` | Captures eligibility without ever defaulting to `yes`. |
| `ck_funding_opportunities_status` | CHECK IN (`draft`, `published`, `archived`) | Publication lifecycle (follows task/PRD over DBML's `active`). |
| `ck_funding_opportunities_published_requires_verification` | CHECK `status <> 'published' OR (source_url IS NOT NULL AND verified_at IS NOT NULL)` | An opportunity cannot be published without a source and verification timestamp. |
| `ck_funding_opportunities_verification_status` | CHECK IN (`unverified`, `verified`, `needs_recheck`, `rejected`, `stale`), NOT NULL default `unverified` | Keeps verification state constrained. |
| `ix_funding_opportunities_title` | Index | Text/title search and ordering. |
| `ix_funding_opportunities_funding_type` | Index | Filter by funding type. |
| `ix_funding_opportunities_status` | Index | Filter by publication status. |
| `ix_funding_opportunities_international_eligibility` | Index | Filter by international eligibility. |
| `ix_funding_opportunities_verification_status` | Index | Filter by verification state. |
| `ix_funding_opportunities_verified_at` | Index | Sort/filter by verification time. |

## funding_cycles

| Name | Kind | Why it exists |
|---|---|---|
| `pk_funding_cycles` (`id`) | Primary key | Stable UUID identity for cycles. |
| `uq_funding_cycles_funding_opportunity_id` (`funding_opportunity_id`, `cycle_name`, `academic_year`) NULLS NOT DISTINCT | Unique constraint (Postgres 16) | Prevents duplicate cycles per opportunity, including when `cycle_name`/`academic_year` are NULL (NULLs count as equal). |
| `ck_funding_cycles_amount_range` | CHECK `amount_min IS NULL OR amount_max IS NULL OR amount_min <= amount_max` | Prevents inverted pay ranges when both bounds are present. |
| `ck_funding_cycles_application_date_order` | CHECK `application_open_date IS NULL OR application_deadline IS NULL OR application_open_date <= application_deadline` | Prevents deadlines before the application opens. |
| `ck_funding_cycles_status` | CHECK IN (`open`, `closed`, `upcoming`, `unknown`), NOT NULL default `unknown` | Cycle lifecycle; DBML typo fixed to varchar(50) default `unknown`. |
| `ck_funding_cycles_international_eligibility` | CHECK IN (`yes`, `no`, `unknown`), NOT NULL default `unknown` | Never defaults to `yes`. |
| `ck_funding_cycles_recruitment_status` | CHECK IN (`open`, `closed`, `unknown`), NOT NULL default `unknown` | Recruitment state for supervisor-funded cycles. |
| `ck_funding_cycles_verification_status` | CHECK IN (`unverified`, `verified`, `needs_recheck`, `rejected`, `stale`), NOT NULL default `unverified` | Verification state. |
| `fk_funding_cycles_funding_opportunity_id_funding_opportunities` | FK `funding_opportunities.id` ON DELETE RESTRICT | Cycles are never hard-deleted with their parent opportunity. |
| `ix_funding_cycles_funding_opportunity_id` | Index | Fast lookup of an opportunity's cycles. |
| `ix_funding_cycles_application_deadline` | Index | Upcoming deadline queries. |
| `ix_funding_cycles_status` | Index | Filter by cycle status. |
| `ix_funding_cycles_recruitment_status` | Index | Filter by recruitment status. |
| `ix_funding_cycles_international_eligibility` | Index | Filter by international eligibility. |
| `ix_funding_cycles_verification_status` | Index | Filter by verification state. |
| `ix_funding_cycles_verified_at` | Index | Sort/filter by verification time. |

## funding_opportunity_professors

| Name | Kind | Why it exists |
|---|---|---|
| `pk_funding_opportunity_professors` (`funding_opportunity_id`, `professor_id`) | Composite primary key | One link row per opportunity-professor pair. |
| `fk_funding_opportunity_professors_funding_opportunity_id_...` | FK `funding_opportunities.id` ON DELETE CASCADE | Deleting an opportunity removes its association rows. |
| `fk_funding_opportunity_professors_professor_id_professors` | FK `professors.id` ON DELETE CASCADE | Deleting a professor removes its association rows only. |
| `ix_funding_opportunity_professors_professor_id` | Index | Reverse lookup: an opportunity for a professor. |

## funding_cycle_universities

| Name | Kind | Why it exists |
|---|---|---|
| `pk_funding_cycle_universities` (`funding_cycle_id`, `university_id`) | Composite primary key | One link row per cycle-university pair. |
| `fk_funding_cycle_universities_funding_cycle_id_funding_cycles` | FK ON DELETE CASCADE | Removing a cycle removes its association rows. |
| `fk_funding_cycle_universities_university_id_universities` | FK ON DELETE CASCADE | Removing a university removes its association rows. |
| `ix_funding_cycle_universities_university_id` | Index | Reverse lookup: cycles at a university. |

## verification_history

Rows are **append-only by convention**: the repository layer exposes no update
or delete helpers. The database does not enforce append-only; it only enforces
the constraints below.

| Name | Kind | Why it exists |
|---|---|---|
| `pk_verification_history` (`id`) | Primary key | Stable audit event identity. |
| `chk_vh_single_target` | CHECK `num_nonnulls(funding_cycle_id, funding_opportunity_id, professor_id) = 1` | Exactly one target per history row (polymorphic audit trail cannot have zero or multiple targets). |
| `ck_verification_history_verification_status` | CHECK IN (`unverified`, `verified`, `needs_recheck`, `rejected`, `stale`) | Matches the record status set. |
| `ck_verification_history_verification_method` | CHECK IN (`manual`, `automated`) | Constrains how the verification happened. |
| `fk_verification_history_funding_cycle_id_funding_cycles` | FK ON DELETE RESTRICT | A cycle cannot be deleted away from its audit trail. |
| `fk_verification_history_funding_opportunity_id_funding__a62c` | FK ON DELETE RESTRICT | An opportunity cannot be deleted away from its audit trail. |
| `fk_verification_history_professor_id_professors` | FK ON DELETE RESTRICT | A professor cannot be deleted away from its audit trail. |
| `fk_verification_history_verified_by_users` | FK `users.id` ON DELETE SET NULL | History outlives a deleted user while preserving the event. |
| `ix_verification_history_funding_cycle_id` | Index | Target lookup. |
| `ix_verification_history_funding_opportunity_id` | Index | Target lookup. |
| `ix_verification_history_professor_id` | Index | Target lookup. |
| `ix_verification_history_verification_status` | Index | Filter by resulting state. |
| `ix_verification_history_verified_at` | Index | Sort/filter by verification time. |
| `ix_verification_history_verified_by` | Index | Audit by admin user. |

## data_sources, source_universities, ingestion_runs

`permission_status` is a real `varchar` column with a CHECK (not hidden in the
JSONB `configuration`) so the scheduler can filter and index approved sources
and reliably reject sources whose permission is not `approved`.

### data_sources

| Name | Kind | Why it exists |
|---|---|---|
| `pk_data_sources` (`id`) | Primary key | Stable source identity. |
| `uq_data_sources_adapter_key` (`adapter_key`, `base_url`) | Unique constraint | Prevents registering the same adapter against the same base URL twice. |
| `ck_data_sources_access_method` | CHECK IN (`official_api`, `permitted_web_extraction`, `manual`, `unreviewed`) | Access method state machine, default `unreviewed`. |
| `ck_data_sources_permission_status` | CHECK IN (`approved`, `conditional`, `denied`, `unreviewed`), NOT NULL default `unreviewed` | Scheduler safety gate; starts unreviewed, never implicitly approved. |
| `ix_data_sources_source_type` | Index | Filter by source type. |
| `ix_data_sources_access_method` | Index | Filter by access method. |
| `ix_data_sources_permission_status` | Index | Scheduler queries approved sources. |
| `ix_data_sources_is_active` | Index | Enable/disable filtering. |
| `ix_data_sources_next_scheduled_run_at` | Index | Scheduler due-source queries. |
| `ix_data_sources_review_due_at` | Index | Permission review due queries. |

### source_universities

| Name | Kind | Why it exists |
|---|---|---|
| `pk_source_universities` (`source_id`, `university_id`) | Composite primary key | One mapping per source-university pair. |
| `fk_source_universities_source_id_data_sources` | FK `data_sources.id` ON DELETE CASCADE | Deleting a source removes its coverage mappings. |
| `fk_source_universities_university_id_universities` | FK `universities.id` ON DELETE CASCADE | Deleting a university removes its coverage mappings. |
| `ix_source_universities_university_id` | Index | Reverse lookup: which sources cover a university. |

### ingestion_runs

| Name | Kind | Why it exists |
|---|---|---|
| `pk_ingestion_runs` (`id`) | Primary key | Stable run identity. |
| `ck_ingestion_runs_status` | CHECK IN (`running`, `succeeded`, `failed`, `partial`) | Run lifecycle state. |
| `fk_ingestion_runs_source_id_data_sources` | FK `data_sources.id` ON DELETE RESTRICT | Preserve run history; a source with runs cannot be silently deleted. |
| `fk_ingestion_runs_retry_of_run_id_ingestion_runs` | Self-FK `ingestion_runs.id` ON DELETE SET NULL | Links a retry to its original run; deleting the original keeps the retry row but clears the link. |
| `ix_ingestion_runs_source_id` | Index | Lookup runs per source. |
| `ix_ingestion_runs_status` | Index | Filter by run state. |
| `ix_ingestion_runs_started_at` | Index | Time-order queries. |
| `ix_ingestion_runs_source_id_started_at` | Composite index | Latest runs for one source. |
| `ix_ingestion_runs_retry_of_run_id` | Index | Find retries of a run. |

## source_records

`external_id` stays nullable, so the dedupe unique key uses Postgres
`NULLS NOT DISTINCT`: ordinary unique constraints treat every NULL as distinct
and would allow unlimited duplicate mappings for records with no external id.
With `NULLS NOT DISTINCT`, duplicate `(source_id, entity_type, external_id)`
rows are rejected even when `external_id` or other nullable key parts are NULL.
`chk_sr_single_target` requires exactly one target FK to be non-null **and** the
entity_type to name that same target.

`last_ingestion_run_id` is nullable with `ON DELETE SET NULL` (renamed from
DBML's non-null `ingestion_run_id`) so old ingestion runs can be cleaned up
later without deleting the source mappings they touched.

| Name | Kind | Why it exists |
|---|---|---|
| `pk_source_records` (`id`) | Primary key | Stable mapping identity. |
| `chk_sr_single_target` | CHECK `num_nonnulls(university_id, professor_id, funding_opportunity_id, funding_cycle_id) = 1 AND (target matches entity_type)` | One canonical target per source record and consistent type. |
| `ck_source_records_entity_type` | CHECK IN (`university`, `professor`, `funding_opportunity`, `funding_cycle`) | Constrained entity types. |
| `uq_source_records_source_id` (`source_id`, `entity_type`, `external_id`) NULLS NOT DISTINCT | Unique constraint | Ingestion dedupe key; NULLs treated equal. |
| `fk_source_records_source_id_data_sources` | FK ON DELETE RESTRICT | Deleting a source must not delete its record mappings (provenance/dedupe history); the source must be cleaned up explicitly after mappings are gone. |
| `fk_source_records_last_ingestion_run_id_ingestion_runs` | FK ON DELETE SET NULL | Old runs can be cleaned up without losing mappings. |
| `fk_source_records_university_id_universities` | FK ON DELETE RESTRICT | Preserve provenance mapping for canonical rows. |
| `fk_source_records_professor_id_professors` | FK ON DELETE RESTRICT | Preserve provenance mapping. |
| `fk_source_records_funding_opportunity_id_funding_opportunities` | FK ON DELETE RESTRICT | Preserve provenance mapping. |
| `fk_source_records_funding_cycle_id_funding_cycles` | FK ON DELETE RESTRICT | Preserve provenance mapping. |
| `ix_source_records_source_id`, `ix_source_records_last_ingestion_run_id`, `ix_source_records_content_hash` | Indexes | Lookup by source/run/content hash. |
| `ix_source_records_university_id`, `ix_source_records_professor_id`, `ix_source_records_funding_opportunity_id`, `ix_source_records_funding_cycle_id` | Indexes | Reverse lookup by canonical target. |
| `ix_source_records_entity_type`, `ix_source_records_external_id` | Indexes | Filtering/inspection of ingestion mappings. |

## admin_audit_log

`entity_id` has **no foreign key by design**: the log is polymorphic
(`entity_type` + `entity_id` can point at any entity table) and audit rows must
survive deletion of the entity they describe.

| Name | Kind | Why it exists |
|---|---|---|
| `pk_admin_audit_log` (`id`) | Primary key | Stable audit row identity. |
| `fk_admin_audit_log_admin_user_id_users` | FK `users.id` ON DELETE SET NULL | Audit rows outlive deleted admins. |
| `ix_admin_audit_log_admin_user_id` | Index | Audit by admin. |
| `ix_admin_audit_log_entity_type_entity_id` | Composite index | Lookup history for an entity. |
| `ix_admin_audit_log_created_at` | Index | Time-order audit entries. |

## Migration notes

### M3.1/M3.2 (532ed5dde924)

- Autogenerate emitted explicit `CheckConstraint` lines for:
  `ck_funding_opportunities_published_requires_verification`,
  `ck_funding_cycles_amount_range`,
  `ck_funding_cycles_application_date_order`,
  and `ck_professor_affiliations_date_order`.
- It also emitted the partial unique index
  `uq_professor_affiliations_one_primary` with `postgresql_where`.
- Enum `CHECK` constraints were **not** emitted as standalone
  `op.create_check_constraint` calls; they are created from
  `sa.Enum(..., native_enum=False, create_constraint=True)` columns and were
  verified to exist with the expected names in Postgres after `upgrade head`.
- The composite unique constraint carries `postgresql_nulls_not_distinct=True`
  and appears in the migration as `UNIQUE NULLS NOT DISTINCT`.

### M3.3/M3.4 (5054da921261)

- Autogenerate detected all new tables/indexes and the explicit
  `chk_vh_single_target`, `chk_sr_single_target`, and
  `uq_source_records_source_id` (`NULLS NOT DISTINCT`) definitions.
- **Added by hand:** because the three record tables already had a
  `verification_status` CHECK/default from M3.2, autogenerate did not detect
  the status-value change. The migration manually drops the old
  `ck_*_verification_status` constraints, maps existing `unknown`/`pending`
  rows to `unverified` (`verified`/`stale` preserved), sets server default
  `unverified`, and recreates the CHECK constraints with the new five values.
  Downgrade reverses the mapping/default/checks.
- Enum `CHECK` constraints for new tables are still created implicitly from the
  `sa.Enum` columns and were verified present in Postgres.
- Migration was tested on a populated database at revision `532ed5dde924`:
  existing rows survived with mapped statuses, a default new insert got
  `unverified`, and downgrade restored old statuses.
