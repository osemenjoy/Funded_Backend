# Seed data tooling

The seed tooling imports hand-curated catalogue data (universities, funding
opportunities, and funding cycles) from CSV files. It validates all files
before writing, and every write goes through the same service functions used by
the admin API. That means validation rules, database constraints, publish
gates, verification history, and `admin_audit_log` rows all behave exactly as
they do through the API.

## Layout

- `seed/templates/` contains example CSV files with two clearly fake rows per
  file. Every template slug starts with `example-`.
- `seed/batch1/` is the real first batch directory. Put your real
  `universities.csv`, `opportunities.csv`, and `cycles.csv` here.
- `seed/batch1/last_run_report.txt` is written after an `--apply` run and is
  git-ignored.

Two safety rules are enforced:

1. Any row whose slug starts with `example-` is refused.
2. Any file/directory under `seed/templates/` is refused as a whole.

## Columns and allowed values

Blank cells are trimmed. Unless a column is marked required, leaving it blank
stores `NULL` (or the documented default). URLs must be valid `http` or
`https` URLs. Dates must be `YYYY-MM-DD`.

### `universities.csv`

Required: `slug`, `name`, `country`; `province` is required when `country` is
Canada.

| Column | Meaning / allowed values |
|---|---|
| `slug` | URL-safe identifier, unique within the file (and unique per country in the database). Must not start with `example-`. |
| `name` | Official institution name. Required. |
| `country` | Country name. Required. Canadian rows are normalised to `Canada`. |
| `province` | Two-letter Canadian province/territory code (`AB`, `BC`, `MB`, `NB`, `NL`, `NS`, `NT`, `NU`, `ON`, `PE`, `QC`, `SK`, `YT`) when `country` is Canada. Required for Canada; uppercased on import. |
| `city` | City name (optional). |
| `website_url` | Official university website URL (optional, validated when present). |
| `institution_type` | Optional free text such as `public` or `private`. |

### `opportunities.csv`

Required: `slug`, `title`, `funding_type`, `provider_name`, `description`,
`official_url`, `source_url`, `human_checked`; `checked_on` is required when
`human_checked` is `yes`.

| Column | Meaning / allowed values |
|---|---|
| `slug` | Stable identifier, unique within the file. Must not start with `example-`. |
| `title` | Opportunity title. Required. |
| `funding_type` | One of `scholarship`, `bursary`, `grant`, `studentship`, `tuition_waiver`, `ra_ship`, `ta_ship`, `departmental_package`, `other`. `supervisor_funded_position` is rejected in this batch because that type requires at least one linked professor id, and this batch's CSV format does not include professor records or links. |
| `provider_name` | Organisation offering the funding. Required. |
| `provider_type` | Optional category such as `government`, `university`, `foundation`. |
| `description` | Short description in your own words (one or two sentences), linking to the source. Required. |
| `funding_coverage` | Optional short summary of what is covered, e.g. `partial tuition`. |
| `official_url` | Official page for the opportunity. Required; valid `http`/`https` URL. |
| `source_url` | Page where you verified the information. Required; valid `http`/`https` URL. Used as verification evidence. |
| `international_eligibility` | `yes`, `no`, or `unknown`. Blank is treated as `unknown` and never as `yes`. |
| `eligible_degree_levels` | Optional semicolon-separated list, e.g. `masters;phd`. |
| `university_slugs` | Optional semicolon-separated list of university slugs from `universities.csv` or the database. Every referenced slug must exist. These universities are linked to the opportunity's cycles. |
| `checked_on` | Date (`YYYY-MM-DD`) the official page was last opened by a human. Required when `human_checked` is `yes`. |
| `human_checked` | `yes` or `no`. Required. Use `yes` only if a human opened the official page on `checked_on`. |

### `cycles.csv`

Required: `opportunity_slug`, `cycle_name`, `academic_year`, `source_url`.

| Column | Meaning / allowed values |
|---|---|
| `opportunity_slug` | Slug of an opportunity in `opportunities.csv` or the database. Required. Must not start with `example-`. |
| `cycle_name` | Cycle label, e.g. `Fall`. Required. Together with `opportunity_slug` and `academic_year` this is the idempotency key. |
| `academic_year` | Academic year label, e.g. `2026/2027`. Required. |
| `intake` | Optional intake label, e.g. `Fall 2026`. |
| `application_open_date` | Date the application opens (`YYYY-MM-DD`), or blank when not stated. |
| `application_deadline` | Deadline date (`YYYY-MM-DD`), or blank when not stated. Must not be before `application_open_date`. |
| `amount_min` | Minimum funding amount as a number, or blank when not stated. Must not be greater than `amount_max`. |
| `amount_max` | Maximum funding amount as a number, or blank when not stated. |
| `currency` | Optional three-letter ISO currency code, e.g. `CAD`; uppercased on import. |
| `international_eligibility` | `yes`, `no`, or `unknown`. Blank is treated as `unknown`, never `yes`. |
| `application_url` | Optional valid `http`/`https` application URL. |
| `source_url` | Official page where the cycle is documented. Required; valid `http`/`https` URL. |

Duplicate slugs inside a file, duplicate cycle keys, missing required fields,
invalid enum values, invalid URLs/dates/numbers, impossible date/amount ranges,
invalid Canadian province codes, and unknown university/opportunity references
are all reported with the file name and row number. Validation writes nothing.

## Data entry rules

- Use official sources only. Every opportunity/cycle must point to the official
  page in `official_url`/`source_url` and the page you checked in `source_url`.
- `international_eligibility` is `unknown` unless the official page explicitly
  states whether international students are eligible. Never assume `yes`.
- A blank `international_eligibility` cell is treated as `unknown`; it never
  defaults to `yes`.
- Write descriptions in your own words, one or two sentences, linking to the
  source.
- Leave dates and amounts blank when the official page does not state them.
  Do not guess.
- Set `human_checked = yes` only after you personally opened the official page
  that day. Set `checked_on` to that date. The importer verifies only rows whose
  `checked_on` is within the last 7 days (`VERIFICATION_MAX_AGE_DAYS = 7`), so
  `verified_at` reflects a real, recent human check.
- Do not put fake `example-` rows in a real batch. They are only for
  `seed/templates/`.

Validation also allows references to rows already in the database, so a later
batch can reuse universities/opportunities imported earlier.

## Commands

Always run from the repository root with the application environment loaded.
`--admin-email` must be an existing, active admin user (use `make-admin` first
if needed).

### 1. Validate / dry run (default, writes nothing)

```bash
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com
```

This validates all three files, prints every problem with file and row number,
and prints what `--apply` would create, update, leave unchanged, skip, or fail.
No database rows and no report file are written.

### 2. Apply

```bash
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com --apply
```

Creates/updates universities, draft opportunities, and cycles in that order,
one transaction per row. Re-running the same command is idempotent: unchanged
rows are not written and no new audit rows are created. The summary report is
written to `seed/batch1/last_run_report.txt`.

### 3. Apply and verify recently human-checked opportunities

```bash
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com --apply --verify
```

Only rows with `human_checked = yes` and `checked_on` within the last 7 days
are verified through `record_verification` (`status=verified`,
`evidence_url=source_url`, notes `Seed batch import <checked_on>`). Rows that do
not qualify are skipped and listed with the reason. Already-verified rows from
the same batch are left unchanged on a repeat run.

### 4. Apply, verify, and publish

```bash
uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com --apply --verify --publish
```

Publishes only opportunities whose verification status is `verified`, through
`publish_opportunity`. Any opportunity rejected by the publish gate is reported
as `BLOCKED` and is not forced through.

`--verify` and `--publish` without `--apply` are also dry runs: they show what
would be verified/published without writing.

### 5. Check consistency after import

```bash
uv run python -m app.cli check-verification
```

Exits `0` with no issues, or `1` if it finds `unexplained state` or `mismatch`
inconsistencies.

## Worked dry-run example

Illustrative output structure for a batch with two universities, one
opportunity, and one cycle:

```text
$ uv run python -m app.cli seed --dir seed/batch1 --admin-email admin@example.com
DRY RUN seed import for seed/batch1

Row actions:
[universities] WOULD CREATE <university-slug> (universities.csv row 2)
[universities] WOULD CREATE <university-slug-2> (universities.csv row 3)
[opportunities] WOULD CREATE <opportunity-slug> (opportunities.csv row 2)
[cycles] WOULD CREATE <opportunity-slug>/<cycle-name>/<academic-year> (cycles.csv row 2)

Summary:
Step           created  updated  unchanged  skipped  failed
--------------  -------  -------  ---------  -------  ------
universities    2        0        0          0        0
opportunities   1        0        0          0        0
cycles          1        0        0          0        0
TOTAL           4        0        0          0        0
```

With `--apply --verify --publish` on the same qualifying batch, the report adds
`verify` and `publish` rows and writes the same summary to
`seed/batch1/last_run_report.txt`.

If you try to import the template directory directly, the whole run is refused:

```text
$ uv run python -m app.cli seed --dir seed/templates --admin-email admin@example.com
Error: refusing to import files under seed/templates/ (seed/templates)
```
