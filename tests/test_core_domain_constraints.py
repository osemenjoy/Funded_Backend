import uuid
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.funding.models import (
    FundingCycle,
    FundingCycleUniversity,
    FundingOpportunity,
    FundingOpportunityProfessor,
    FundingType,
    InternationalEligibility,
    OpportunityStatus,
)
from app.modules.professors.models import (
    Professor,
    ProfessorAffiliation,
    ProfessorResearchArea,
    ResearchArea,
)
from app.modules.universities.models import University
from app.modules.verification.service import record_verification


def _university(db: Session, **overrides: object) -> University:
    suffix = uuid.uuid4().hex[:8]
    values: dict[str, object] = {
        "name": f"University {suffix}",
        "slug": f"uni-{suffix}",
        "country": "Canada",
    }
    values.update(overrides)
    university = University(**values)  # type: ignore[arg-type]
    db.add(university)
    db.flush()
    return university


def _professor(db: Session, **overrides: object) -> Professor:
    values: dict[str, object] = {"full_name": f"Professor {uuid.uuid4().hex[:8]}"}
    values.update(overrides)
    professor = Professor(**values)  # type: ignore[arg-type]
    db.add(professor)
    db.flush()
    return professor


def _opportunity(db: Session, **overrides: object) -> FundingOpportunity:
    suffix = uuid.uuid4().hex[:8]
    values: dict[str, object] = {
        "title": f"Funding {suffix}",
        "slug": f"funding-{suffix}",
        "funding_type": FundingType.SCHOLARSHIP,
    }
    values.update(overrides)
    opportunity = FundingOpportunity(**values)  # type: ignore[arg-type]
    db.add(opportunity)
    db.flush()
    return opportunity


def _cycle(db: Session, opportunity: FundingOpportunity, **overrides: object) -> FundingCycle:
    values: dict[str, object] = {"funding_opportunity_id": opportunity.id}
    values.update(overrides)
    cycle = FundingCycle(**values)  # type: ignore[arg-type]
    db.add(cycle)
    db.flush()
    return cycle


def test_university_country_slug_unique(db_session: Session) -> None:
    _university(db_session, slug="same-slug", country="Canada")

    duplicate = University(name="Another", slug="same-slug", country="Canada")
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_professor_openalex_id_unique(db_session: Session) -> None:
    _professor(db_session, openalex_id="W123")

    db_session.add(Professor(full_name="Other Professor", openalex_id="W123"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_research_area_name_unique(db_session: Session) -> None:
    db_session.add(ResearchArea(name="Machine Learning"))
    db_session.flush()

    db_session.add(ResearchArea(name="Machine Learning"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_professor_research_area_duplicate_rejected(db_session: Session) -> None:
    professor = _professor(db_session)
    area = ResearchArea(name=f"Area {uuid.uuid4().hex[:8]}")
    db_session.add(area)
    db_session.flush()
    db_session.add(ProfessorResearchArea(professor_id=professor.id, research_area_id=area.id))
    db_session.flush()

    db_session.add(ProfessorResearchArea(professor_id=professor.id, research_area_id=area.id))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_duplicate_professor_affiliation_rejected(db_session: Session) -> None:
    professor = _professor(db_session)
    university = _university(db_session)
    db_session.add(ProfessorAffiliation(professor_id=professor.id, university_id=university.id))
    db_session.flush()

    db_session.add(ProfessorAffiliation(professor_id=professor.id, university_id=university.id))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_two_primary_affiliations_rejected(db_session: Session) -> None:
    professor = _professor(db_session)
    first = _university(db_session)
    second = _university(db_session)
    db_session.add_all(
        [
            ProfessorAffiliation(
                professor_id=professor.id, university_id=first.id, is_primary=True
            ),
            ProfessorAffiliation(
                professor_id=professor.id, university_id=second.id, is_primary=True
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_non_primary_affiliations_allowed(db_session: Session) -> None:
    professor = _professor(db_session)
    first = _university(db_session)
    second = _university(db_session)
    db_session.add_all(
        [
            ProfessorAffiliation(
                professor_id=professor.id, university_id=first.id, is_primary=False
            ),
            ProfessorAffiliation(
                professor_id=professor.id, university_id=second.id, is_primary=False
            ),
        ]
    )

    db_session.flush()


def test_affiliation_end_before_start_rejected(db_session: Session) -> None:
    professor = _professor(db_session)
    university = _university(db_session)
    db_session.add(
        ProfessorAffiliation(
            professor_id=professor.id,
            university_id=university.id,
            start_date=date(2025, 1, 1),
            end_date=date(2024, 1, 1),
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("professors", "recruitment_status"),
        ("professors", "verification_status"),
        ("funding_opportunities", "funding_type"),
        ("funding_opportunities", "international_eligibility"),
        ("funding_opportunities", "status"),
        ("funding_opportunities", "verification_status"),
        ("funding_cycles", "status"),
        ("funding_cycles", "recruitment_status"),
        ("funding_cycles", "international_eligibility"),
        ("funding_cycles", "verification_status"),
    ],
)
def test_invalid_enum_value_rejected(db_session: Session, table: str, column: str) -> None:
    if table == "professors":
        row_id = _professor(db_session).id
    elif table == "funding_opportunities":
        row_id = _opportunity(db_session).id
    else:
        opportunity = _opportunity(db_session)
        row_id = _cycle(db_session, opportunity).id

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(f"UPDATE {table} SET {column} = :value WHERE id = :id"),
            {"value": "not_an_allowed_value", "id": row_id},
        )
    db_session.rollback()


def test_funding_cycle_amount_range_rejected(db_session: Session) -> None:
    opportunity = _opportunity(db_session)

    with pytest.raises(IntegrityError):
        _cycle(db_session, opportunity, amount_min=5000, amount_max=1000)
        db_session.flush()
    db_session.rollback()


def test_funding_cycle_amount_equal_allowed(db_session: Session) -> None:
    opportunity = _opportunity(db_session)

    _cycle(db_session, opportunity, amount_min=1000, amount_max=1000)


def test_funding_cycle_application_date_order_rejected(db_session: Session) -> None:
    opportunity = _opportunity(db_session)

    with pytest.raises(IntegrityError):
        _cycle(
            db_session,
            opportunity,
            application_open_date=date(2026, 2, 1),
            application_deadline=date(2026, 1, 1),
        )
        db_session.flush()
    db_session.rollback()


def test_funding_cycle_null_duplicate_rejected(db_session: Session) -> None:
    opportunity = _opportunity(db_session)
    _cycle(db_session, opportunity, cycle_name="Fall", academic_year=None)

    with pytest.raises(IntegrityError):
        _cycle(db_session, opportunity, cycle_name="Fall", academic_year=None)
        db_session.flush()
    db_session.rollback()


def test_funding_cycle_same_name_different_year_allowed(db_session: Session) -> None:
    opportunity = _opportunity(db_session)
    _cycle(db_session, opportunity, cycle_name="Fall", academic_year="2025/2026")
    _cycle(db_session, opportunity, cycle_name="Fall", academic_year="2026/2027")


def test_published_opportunity_requires_source_url_and_verified_at(
    db_session: Session,
) -> None:
    opportunity = _opportunity(db_session, status=OpportunityStatus.DRAFT)

    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE funding_opportunities SET status = 'published' WHERE id = :id"),
            {"id": opportunity.id},
        )
    db_session.rollback()

    missing_verified = _opportunity(db_session, source_url="https://example.com")
    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE funding_opportunities SET status = 'published' WHERE id = :id"),
            {"id": missing_verified.id},
        )
    db_session.rollback()

    missing_source = _opportunity(db_session, source_url="https://example.com")
    missing_source_id = missing_source.id
    record_verification(
        db_session,
        None,
        "funding_opportunity",
        missing_source_id,
        "verified",
        "automated",
        "https://example.com/evidence",
    )
    db_session.expire_all()
    refreshed_missing_source = db_session.get(FundingOpportunity, missing_source_id)
    assert refreshed_missing_source is not None
    refreshed_missing_source.source_url = None
    db_session.commit()
    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE funding_opportunities SET status = 'published' WHERE id = :id"),
            {"id": missing_source_id},
        )
    db_session.rollback()


def test_published_opportunity_allowed_with_source_and_verified_at(
    db_session: Session,
) -> None:
    opportunity = _opportunity(db_session, source_url="https://example.com")
    opportunity_id = opportunity.id
    record_verification(
        db_session,
        None,
        "funding_opportunity",
        opportunity_id,
        "verified",
        "automated",
        "https://example.com/evidence",
    )
    db_session.expire_all()
    refreshed = db_session.get(FundingOpportunity, opportunity_id)
    assert refreshed is not None
    refreshed.status = OpportunityStatus.PUBLISHED
    db_session.commit()

    assert refreshed.status is OpportunityStatus.PUBLISHED


def test_international_eligibility_defaults_to_unknown(db_session: Session) -> None:
    opportunity = _opportunity(db_session)
    cycle = _cycle(db_session, opportunity)
    db_session.refresh(opportunity)
    db_session.refresh(cycle)

    assert opportunity.international_eligibility is InternationalEligibility.UNKNOWN
    assert cycle.international_eligibility is InternationalEligibility.UNKNOWN


def test_deleting_university_with_affiliation_is_restricted(db_session: Session) -> None:
    professor = _professor(db_session)
    university = _university(db_session)
    db_session.add(ProfessorAffiliation(professor_id=professor.id, university_id=university.id))
    db_session.flush()

    db_session.delete(university)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_deleting_opportunity_with_cycle_is_restricted(db_session: Session) -> None:
    opportunity = _opportunity(db_session)
    _cycle(db_session, opportunity)

    db_session.delete(opportunity)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_deleting_professor_cascades_only_association_rows(
    db_session: Session,
) -> None:
    professor = _professor(db_session)
    university = _university(db_session)
    area = ResearchArea(name=f"Area {uuid.uuid4().hex[:8]}")
    opportunity = _opportunity(db_session)
    db_session.add(area)
    db_session.flush()
    db_session.add_all(
        [
            ProfessorAffiliation(professor_id=professor.id, university_id=university.id),
            ProfessorResearchArea(professor_id=professor.id, research_area_id=area.id),
            FundingOpportunityProfessor(
                funding_opportunity_id=opportunity.id, professor_id=professor.id
            ),
        ]
    )
    db_session.flush()
    professor_id = professor.id
    affiliation_id = db_session.scalar(
        select(ProfessorAffiliation.id).where(ProfessorAffiliation.professor_id == professor_id)
    )
    area_id = area.id
    opportunity_id = opportunity.id
    university_id = university.id

    db_session.delete(professor)
    db_session.flush()
    db_session.expire_all()

    assert affiliation_id is not None
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(ProfessorAffiliation)
            .where(ProfessorAffiliation.id == affiliation_id)
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(ProfessorResearchArea)
            .where(ProfessorResearchArea.professor_id == professor_id)
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(FundingOpportunityProfessor)
            .where(FundingOpportunityProfessor.professor_id == professor_id)
        )
        == 0
    )
    assert db_session.get(University, university_id) is not None
    assert db_session.get(ResearchArea, area_id) is not None
    assert db_session.get(FundingOpportunity, opportunity_id) is not None


def test_deleting_cycle_cascades_funding_cycle_universities(
    db_session: Session,
) -> None:
    opportunity = _opportunity(db_session)
    cycle = _cycle(db_session, opportunity)
    university = _university(db_session)
    db_session.add(FundingCycleUniversity(funding_cycle_id=cycle.id, university_id=university.id))
    db_session.flush()
    cycle_id = cycle.id
    link_count = db_session.scalar(
        select(func.count())
        .select_from(FundingCycleUniversity)
        .where(FundingCycleUniversity.funding_cycle_id == cycle_id)
    )
    assert link_count == 1

    db_session.delete(cycle)
    db_session.flush()

    assert (
        db_session.scalar(
            select(func.count())
            .select_from(FundingCycleUniversity)
            .where(FundingCycleUniversity.funding_cycle_id == cycle_id)
        )
        == 0
    )
