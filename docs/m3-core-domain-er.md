# M3 Core Domain ER Diagram (M3.1 + M3.2)

```mermaid
erDiagram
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

    universities ||--o{ professor_affiliations : "affiliated with (university delete RESTRICT)"
    professors ||--o{ professor_affiliations : "has affiliations (CASCADE)"
    professors ||--o{ professor_research_areas : "has research areas (CASCADE)"
    research_areas ||--o{ professor_research_areas : "linked professors (CASCADE)"
    funding_opportunities ||--o{ funding_cycles : "has cycles (RESTRICT)"
    funding_cycles ||--o{ funding_cycle_universities : "offered at (CASCADE)"
    universities ||--o{ funding_cycle_universities : "hosts cycle (CASCADE)"
    funding_opportunities ||--o{ funding_opportunity_professors : "linked professors (CASCADE)"
    professors ||--o{ funding_opportunity_professors : "linked opportunities (CASCADE)"
```
