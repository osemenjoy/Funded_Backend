# M3.1 + M3.2 Core Domain Design Note (E2)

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
| `ck_professors_verification_status` | CHECK IN (`unknown`, `pending`, `verified`, `stale`) | Keeps verification state constrained; default `unknown`. |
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
| `ck_funding_opportunities_verification_status` | CHECK IN (`unknown`, `pending`, `verified`, `stale`) | Keeps verification state constrained. |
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
| `ck_funding_cycles_verification_status` | CHECK IN (`unknown`, `pending`, `verified`, `stale`) | Verification state. |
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

## Migration notes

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
- Nothing had to be added by hand to the generated migration after line-by-line
  review.
