import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User
from app.modules.funding.models import (
    FundingCycle,
    FundingOpportunity,
    FundingType,
)
from app.modules.professors.models import Professor
from app.modules.sources.models import (
    DataSource,
    IngestionRun,
    IngestionRunStatus,
    PermissionStatus,
    SourceEntityType,
    SourceRecord,
)
from app.modules.universities.models import University
from app.modules.verification.models import VerificationHistory, VerificationMethod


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


def _data_source(db: Session, **overrides: object) -> DataSource:
    suffix = uuid.uuid4().hex[:8]
    values: dict[str, object] = {
        "name": f"Source {suffix}",
        "source_type": "api",
        "base_url": f"https://example.com/{suffix}",
        "adapter_key": f"adapter-{suffix}",
    }
    values.update(overrides)
    source = DataSource(**values)  # type: ignore[arg-type]
    db.add(source)
    db.flush()
    return source


def _verification_history(db: Session, **overrides: object) -> VerificationHistory:
    values: dict[str, object] = {
        "verification_status": VerificationStatus.VERIFIED,
        "verification_method": VerificationMethod.MANUAL,
        "verified_at": datetime.now(UTC),
    }
    values.update(overrides)
    history = VerificationHistory(**values)  # type: ignore[arg-type]
    db.add(history)
    db.flush()
    return history


def _source_record(db: Session, source: DataSource, **overrides: object) -> SourceRecord:
    values: dict[str, object] = {
        "source_id": source.id,
        "entity_type": SourceEntityType.UNIVERSITY,
        "external_id": f"ext-{uuid.uuid4().hex[:8]}",
    }
    values.update(overrides)
    record = SourceRecord(**values)  # type: ignore[arg-type]
    db.add(record)
    db.flush()
    return record


def test_verification_history_rejects_zero_targets(db_session: Session) -> None:
    with pytest.raises(IntegrityError):
        _verification_history(db_session)
    db_session.rollback()


def test_verification_history_rejects_two_targets(db_session: Session) -> None:
    professor = _professor(db_session)
    opportunity = _opportunity(db_session)

    with pytest.raises(IntegrityError):
        _verification_history(
            db_session,
            professor_id=professor.id,
            funding_opportunity_id=opportunity.id,
        )
    db_session.rollback()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("verification_status", "not_allowed"),
        ("verification_method", "not_allowed"),
    ],
)
def test_verification_history_rejects_invalid_status_or_method(
    db_session: Session, column: str, value: str
) -> None:
    professor = _professor(db_session)
    history = _verification_history(db_session, professor_id=professor.id)

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(f"UPDATE verification_history SET {column} = :value WHERE id = :id"),
            {"value": value, "id": history.id},
        )
    db_session.rollback()


def test_source_record_rejects_zero_targets(db_session: Session) -> None:
    source = _data_source(db_session)

    with pytest.raises(IntegrityError):
        _source_record(db_session, source, entity_type=SourceEntityType.UNIVERSITY)
    db_session.rollback()


def test_source_record_rejects_two_targets(db_session: Session) -> None:
    source = _data_source(db_session)
    university = _university(db_session)
    professor = _professor(db_session)

    with pytest.raises(IntegrityError):
        _source_record(
            db_session,
            source,
            entity_type=SourceEntityType.UNIVERSITY,
            university_id=university.id,
            professor_id=professor.id,
        )
    db_session.rollback()


def test_source_record_rejects_target_mismatching_entity_type(
    db_session: Session,
) -> None:
    source = _data_source(db_session)
    university = _university(db_session)

    with pytest.raises(IntegrityError):
        _source_record(
            db_session,
            source,
            entity_type=SourceEntityType.PROFESSOR,
            university_id=university.id,
        )
    db_session.rollback()


def test_source_record_duplicate_dedupe_key_rejected(db_session: Session) -> None:
    source = _data_source(db_session)
    first_university = _university(db_session)
    second_university = _university(db_session)
    _source_record(
        db_session,
        source,
        entity_type=SourceEntityType.UNIVERSITY,
        external_id="ext-1",
        university_id=first_university.id,
    )

    with pytest.raises(IntegrityError):
        _source_record(
            db_session,
            source,
            entity_type=SourceEntityType.UNIVERSITY,
            external_id="ext-1",
            university_id=second_university.id,
        )
    db_session.rollback()


def test_source_record_null_external_id_duplicate_rejected(db_session: Session) -> None:
    source = _data_source(db_session)
    first_university = _university(db_session)
    second_university = _university(db_session)
    _source_record(
        db_session,
        source,
        entity_type=SourceEntityType.UNIVERSITY,
        external_id=None,
        university_id=first_university.id,
    )

    with pytest.raises(IntegrityError):
        _source_record(
            db_session,
            source,
            entity_type=SourceEntityType.UNIVERSITY,
            external_id=None,
            university_id=second_university.id,
        )
    db_session.rollback()


def test_data_source_invalid_permission_status_rejected(db_session: Session) -> None:
    source = _data_source(db_session)

    with pytest.raises(IntegrityError):
        db_session.execute(
            text("UPDATE data_sources SET permission_status = :value WHERE id = :id"),
            {"value": "not_allowed", "id": source.id},
        )
    db_session.rollback()


def test_data_source_adapter_key_and_base_url_unique(db_session: Session) -> None:
    _data_source(db_session, adapter_key="same-adapter", base_url="https://example.com/same")

    with pytest.raises(IntegrityError):
        _data_source(db_session, adapter_key="same-adapter", base_url="https://example.com/same")
    db_session.rollback()


def test_data_source_defaults_permission_to_unreviewed(db_session: Session) -> None:
    source = _data_source(db_session)
    db_session.refresh(source)

    assert source.permission_status is PermissionStatus.UNREVIEWED


def test_verification_status_defaults_to_unverified(db_session: Session) -> None:
    professor = _professor(db_session)
    opportunity = _opportunity(db_session)
    cycle = _cycle(db_session, opportunity)
    db_session.refresh(professor)
    db_session.refresh(opportunity)
    db_session.refresh(cycle)

    assert professor.verification_status is VerificationStatus.UNVERIFIED
    assert opportunity.verification_status is VerificationStatus.UNVERIFIED
    assert cycle.verification_status is VerificationStatus.UNVERIFIED


@pytest.mark.parametrize(
    "table",
    ["professors", "funding_opportunities", "funding_cycles"],
)
def test_invalid_verification_status_rejected_on_record_tables(
    db_session: Session, table: str
) -> None:
    if table == "professors":
        row_id = _professor(db_session).id
    elif table == "funding_opportunities":
        row_id = _opportunity(db_session).id
    else:
        opportunity = _opportunity(db_session)
        row_id = _cycle(db_session, opportunity).id

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(f"UPDATE {table} SET verification_status = :value WHERE id = :id"),
            {"value": "not_allowed", "id": row_id},
        )
    db_session.rollback()


def test_deleting_funding_cycle_with_verification_history_restricted(
    db_session: Session,
) -> None:
    opportunity = _opportunity(db_session)
    cycle = _cycle(db_session, opportunity)
    _verification_history(db_session, funding_cycle_id=cycle.id)

    db_session.delete(cycle)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_deleting_data_source_with_source_record_is_restricted(
    db_session: Session,
) -> None:
    source = _data_source(db_session)
    university = _university(db_session)
    _source_record(
        db_session,
        source,
        entity_type=SourceEntityType.UNIVERSITY,
        university_id=university.id,
    )

    db_session.delete(source)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_deleting_ingestion_run_nulls_last_ingestion_run_on_records(
    db_session: Session,
) -> None:
    source = _data_source(db_session)
    university = _university(db_session)
    run = IngestionRun(source_id=source.id, status=IngestionRunStatus.SUCCEEDED)
    db_session.add(run)
    db_session.flush()
    record = _source_record(
        db_session,
        source,
        entity_type=SourceEntityType.UNIVERSITY,
        university_id=university.id,
        last_ingestion_run_id=run.id,
    )
    record_id = record.id
    run_id = run.id

    db_session.delete(run)
    db_session.flush()
    db_session.expire_all()

    refreshed = db_session.get(SourceRecord, record_id)
    assert refreshed is not None
    assert refreshed.last_ingestion_run_id is None
    assert db_session.get(IngestionRun, run_id) is None


def test_deleting_user_nulls_history_and_audit_references_without_deleting_rows(
    db_session: Session,
) -> None:
    suffix = uuid.uuid4().hex[:8]
    user = User(
        full_name="Admin User",
        email=f"admin-{suffix}@example.com",
        password_hash="not-a-real-hash",
    )
    db_session.add(user)
    db_session.flush()
    professor = _professor(db_session)
    history = _verification_history(db_session, professor_id=professor.id, verified_by=user.id)
    audit = AdminAuditLog(
        admin_user_id=user.id,
        action="verify",
        entity_type="professor",
        entity_id=professor.id,
        changes={"verification_status": "verified"},
    )
    db_session.add(audit)
    db_session.flush()
    history_id = history.id
    audit_id = audit.id
    user_id = user.id

    db_session.delete(user)
    db_session.flush()
    db_session.expire_all()

    refreshed_history = db_session.get(VerificationHistory, history_id)
    refreshed_audit = db_session.get(AdminAuditLog, audit_id)
    assert refreshed_history is not None
    assert refreshed_history.verified_by is None
    assert refreshed_audit is not None
    assert refreshed_audit.admin_user_id is None
    assert db_session.get(User, user_id) is None

    remaining = db_session.scalars(
        select(VerificationHistory).where(VerificationHistory.id == history_id)
    ).all()
    assert len(remaining) == 1
