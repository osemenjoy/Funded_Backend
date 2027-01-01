# Current Database ER Diagram (M3.11)

Matches `docs/schema.dbml` and the current SQLAlchemy models.

```mermaid
erDiagram
    users {
        uuid id PK
        varchar full_name
        varchar email UK
        varchar password_hash
        boolean is_email_verified
        boolean is_active
        boolean is_admin
        timestamptz created_at
        timestamptz updated_at
    }

    email_tokens {
        uuid id PK
        uuid user_id FK
        varchar token_hash UK
        timestamptz expires_at
        timestamptz used_at
        varchar purpose
        timestamptz created_at
    }

    refresh_tokens {
        uuid id PK
        uuid user_id FK
        uuid family_id
        varchar token_hash UK
        timestamptz expires_at
        timestamptz revoked_at
        timestamptz created_at
    }

    universities {
        uuid id PK
        varchar name
        varchar slug
        varchar country
        varchar province
        varchar city
        text website_url
        text logo_url
        text description
        varchar institution_type
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    professors {
        uuid id PK
        varchar full_name
        varchar email
        text profile_url
        text personal_website
        text biography
        text research_summary
        varchar recruitment_status
        timestamptz recruitment_verified_at
        varchar verification_status
        varchar openalex_id UK
        timestamptz verified_at
        timestamptz created_at
        timestamptz updated_at
    }

    professor_affiliations {
        uuid id PK
        uuid professor_id FK
        uuid university_id FK
        varchar department
        varchar position
        boolean is_primary
        date start_date
        date end_date
        text profile_url
        timestamptz created_at
        timestamptz updated_at
    }

    research_areas {
        uuid id PK
        varchar name UK
        text description
        timestamptz created_at
    }

    professor_research_areas {
        uuid professor_id PK,FK
        uuid research_area_id PK,FK
    }

    funding_opportunities {
        uuid id PK
        varchar title
        varchar slug UK
        text description
        varchar funding_type
        varchar funding_coverage
        varchar provider_name
        varchar provider_type
        text official_url
        text general_eligibility
        jsonb eligible_degree_levels
        jsonb eligible_nationalities
        varchar international_eligibility
        boolean is_recurring
        varchar status
        text source_url
        varchar verification_status
        timestamptz verified_at
        timestamptz created_at
        timestamptz updated_at
    }

    funding_cycles {
        uuid id PK
        uuid funding_opportunity_id FK
        varchar cycle_name
        varchar academic_year
        varchar intake
        date application_open_date
        date application_deadline
        date start_date
        date end_date
        numeric amount_min
        numeric amount_max
        varchar currency
        text coverage_details
        text eligibility_details
        varchar international_eligibility
        varchar recruitment_status
        text application_url
        text source_url
        varchar status
        varchar verification_status
        timestamptz verified_at
        timestamptz created_at
        timestamptz updated_at
    }

    funding_opportunity_professors {
        uuid funding_opportunity_id PK,FK
        uuid professor_id PK,FK
        timestamptz created_at
    }

    funding_cycle_universities {
        uuid funding_cycle_id PK,FK
        uuid university_id PK,FK
        timestamptz created_at
    }

    verification_history {
        uuid id PK
        uuid funding_cycle_id FK
        uuid funding_opportunity_id FK
        uuid professor_id FK
        varchar verification_status
        varchar verification_method
        text evidence_url
        text notes
        uuid verified_by FK
        timestamptz verified_at
        timestamptz created_at
    }

    data_sources {
        uuid id PK
        varchar name
        varchar source_type
        varchar access_method
        text base_url
        varchar adapter_key
        jsonb configuration
        varchar schedule_frequency
        boolean is_active
        varchar permission_status
        text permission_notes
        text terms_url
        timestamptz robots_checked_at
        timestamptz reviewed_at
        timestamptz review_due_at
        timestamptz last_successful_run_at
        timestamptz next_scheduled_run_at
        timestamptz created_at
        timestamptz updated_at
    }

    source_universities {
        uuid source_id PK,FK
        uuid university_id PK,FK
    }

    ingestion_runs {
        uuid id PK
        uuid source_id FK
        varchar status
        timestamptz started_at
        timestamptz completed_at
        int records_found
        int records_created
        int records_updated
        int records_failed
        text error_message
        jsonb metadata
        uuid retry_of_run_id FK
    }

    source_records {
        uuid id PK
        uuid source_id FK
        uuid last_ingestion_run_id FK
        varchar external_id
        text external_url
        varchar entity_type
        uuid university_id FK
        uuid professor_id FK
        uuid funding_opportunity_id FK
        uuid funding_cycle_id FK
        jsonb raw_data
        varchar content_hash
        timestamptz first_seen_at
        timestamptz last_seen_at
        timestamptz created_at
        timestamptz updated_at
    }

    admin_audit_log {
        uuid id PK
        uuid admin_user_id FK
        varchar action
        varchar entity_type
        uuid entity_id
        jsonb changes
        timestamptz created_at
    }

    users ||--o{ email_tokens : "owns (CASCADE)"
    users ||--o{ refresh_tokens : "owns (CASCADE)"
    users ||--o{ verification_history : "verified_by (SET NULL)"
    users ||--o{ admin_audit_log : "admin_user_id (SET NULL)"

    professors ||--o{ professor_affiliations : "has affiliations (CASCADE)"
    universities ||--o{ professor_affiliations : "affiliated with (university delete RESTRICT)"
    professors ||--o{ professor_research_areas : "has research areas (CASCADE)"
    research_areas ||--o{ professor_research_areas : "linked professors (CASCADE)"

    funding_opportunities ||--o{ funding_cycles : "has cycles (RESTRICT)"
    funding_opportunities ||--o{ funding_opportunity_professors : "linked professors (CASCADE)"
    professors ||--o{ funding_opportunity_professors : "linked opportunities (CASCADE)"
    funding_cycles ||--o{ funding_cycle_universities : "offered at (CASCADE)"
    universities ||--o{ funding_cycle_universities : "hosts cycle (CASCADE)"

    funding_cycles ||--o{ verification_history : "target (RESTRICT)"
    funding_opportunities ||--o{ verification_history : "target (RESTRICT)"
    professors ||--o{ verification_history : "target (RESTRICT)"

    data_sources ||--o{ source_universities : "covers (CASCADE)"
    universities ||--o{ source_universities : "covered by (CASCADE)"
    data_sources ||--o{ ingestion_runs : "runs (RESTRICT)"
    ingestion_runs ||--o{ ingestion_runs : "retry of (SET NULL)"
    data_sources ||--o{ source_records : "maps (RESTRICT)"
    ingestion_runs ||--o{ source_records : "last run (SET NULL)"
    universities ||--o{ source_records : "target (RESTRICT)"
    professors ||--o{ source_records : "target (RESTRICT)"
    funding_opportunities ||--o{ source_records : "target (RESTRICT)"
    funding_cycles ||--o{ source_records : "target (RESTRICT)"
```
