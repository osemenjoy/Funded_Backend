import re
import uuid
from typing import Any

from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.modules.admin.audit import create_changes, record_audit, snapshot_changes
from app.modules.auth.models import User
from app.modules.funding.models import (
    CycleStatus,
    FundingCycle,
    FundingCycleUniversity,
    FundingOpportunity,
    FundingOpportunityProfessor,
    FundingType,
    OpportunityStatus,
)
from app.modules.funding.schemas import (
    FundingCycleCreate,
    FundingCycleRead,
    FundingCycleUpdate,
    FundingOpportunityCreate,
    FundingOpportunityDetail,
    FundingOpportunityRead,
    FundingOpportunityUpdate,
    LinkedProfessorRead,
    LinkedUniversityRead,
)
from app.modules.professors.models import Professor
from app.modules.universities.models import University

_SUPERVISOR_TYPE = FundingType.SUPERVISOR_FUNDED_POSITION
_DUPLICATE_CYCLE_MESSAGE = (
    "A cycle with the same cycle_name and academic_year already exists for this opportunity"
)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "funding-opportunity"


def _opportunity_slug_exists(
    db: Session, slug: str, *, exclude_id: uuid.UUID | None = None
) -> bool:
    query = select(FundingOpportunity.id).where(FundingOpportunity.slug == slug)
    if exclude_id is not None:
        query = query.where(FundingOpportunity.id != exclude_id)
    return db.scalar(query) is not None


def _generate_unique_slug(db: Session, title: str) -> str:
    base = _slugify(title)
    candidate = base
    suffix = 2
    while _opportunity_slug_exists(db, candidate):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _unique_ids(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return sorted(set(ids))


def _validate_professor_ids(db: Session, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    unique = _unique_ids(ids)
    if not unique:
        return []
    existing = set(db.scalars(select(Professor.id).where(Professor.id.in_(unique))).all())
    missing = [str(pid) for pid in unique if pid not in existing]
    if missing:
        raise ValidationError(
            "One or more professor_ids do not exist",
            code="invalid_professor_ids",
            details={"missing_professor_ids": missing},
        )
    return unique


def _validate_university_ids(db: Session, ids: list[uuid.UUID]) -> list[uuid.UUID]:
    unique = _unique_ids(ids)
    if not unique:
        return []
    existing = set(db.scalars(select(University.id).where(University.id.in_(unique))).all())
    missing = [str(uid) for uid in unique if uid not in existing]
    if missing:
        raise ValidationError(
            "One or more university_ids do not exist",
            code="invalid_university_ids",
            details={"missing_university_ids": missing},
        )
    return unique


def _opportunity_professor_ids(db: Session, opportunity_id: uuid.UUID) -> list[uuid.UUID]:
    return sorted(
        db.scalars(
            select(FundingOpportunityProfessor.professor_id).where(
                FundingOpportunityProfessor.funding_opportunity_id == opportunity_id
            )
        ).all()
    )


def _cycle_university_ids(db: Session, cycle_id: uuid.UUID) -> list[uuid.UUID]:
    return sorted(
        db.scalars(
            select(FundingCycleUniversity.university_id).where(
                FundingCycleUniversity.funding_cycle_id == cycle_id
            )
        ).all()
    )


def _replace_opportunity_professors(
    db: Session, opportunity_id: uuid.UUID, professor_ids: list[uuid.UUID]
) -> None:
    db.execute(
        delete(FundingOpportunityProfessor).where(
            FundingOpportunityProfessor.funding_opportunity_id == opportunity_id
        )
    )
    for professor_id in professor_ids:
        db.add(
            FundingOpportunityProfessor(
                funding_opportunity_id=opportunity_id, professor_id=professor_id
            )
        )


def _replace_cycle_universities(
    db: Session, cycle_id: uuid.UUID, university_ids: list[uuid.UUID]
) -> None:
    db.execute(
        delete(FundingCycleUniversity).where(FundingCycleUniversity.funding_cycle_id == cycle_id)
    )
    for university_id in university_ids:
        db.add(FundingCycleUniversity(funding_cycle_id=cycle_id, university_id=university_id))


def _cycle_to_read(db: Session, cycle: FundingCycle) -> FundingCycleRead:
    return FundingCycleRead.model_validate(cycle).model_copy(
        update={"university_ids": _cycle_university_ids(db, cycle.id)}
    )


def _commit_or_conflict(db: Session, message: str, code: str = "integrity_error") -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message, code=code) from exc


def _get_opportunity(db: Session, opportunity_id: uuid.UUID) -> FundingOpportunity:
    opportunity = db.get(FundingOpportunity, opportunity_id)
    if opportunity is None:
        raise NotFoundError("Funding opportunity not found")
    return opportunity


def _get_cycle(db: Session, cycle_id: uuid.UUID) -> FundingCycle:
    cycle = db.get(FundingCycle, cycle_id)
    if cycle is None:
        raise NotFoundError("Funding cycle not found")
    return cycle


def _cycle_duplicate_exists(
    db: Session,
    opportunity_id: uuid.UUID,
    cycle_name: str | None,
    academic_year: str | None,
    *,
    exclude_id: uuid.UUID | None = None,
) -> bool:
    query = select(FundingCycle.id).where(
        FundingCycle.funding_opportunity_id == opportunity_id,
        FundingCycle.cycle_name.is_not_distinct_from(cycle_name),
        FundingCycle.academic_year.is_not_distinct_from(academic_year),
    )
    if exclude_id is not None:
        query = query.where(FundingCycle.id != exclude_id)
    return db.scalar(query) is not None


def _validate_cycle_values(
    *,
    application_open_date: Any,
    application_deadline: Any,
    amount_min: Any,
    amount_max: Any,
) -> None:
    if (
        application_open_date is not None
        and application_deadline is not None
        and application_deadline < application_open_date
    ):
        raise ValidationError(
            "application_deadline must not be before application_open_date",
            code="invalid_date_range",
        )
    if amount_min is not None and amount_max is not None and amount_min > amount_max:
        raise ValidationError(
            "amount_min must not be greater than amount_max",
            code="invalid_amount_range",
        )


def _opportunity_audit_values(
    opportunity: FundingOpportunity, professor_ids: list[uuid.UUID]
) -> dict[str, Any]:
    return {
        "title": opportunity.title,
        "slug": opportunity.slug,
        "description": opportunity.description,
        "funding_type": opportunity.funding_type,
        "funding_coverage": opportunity.funding_coverage,
        "provider_name": opportunity.provider_name,
        "provider_type": opportunity.provider_type,
        "official_url": opportunity.official_url,
        "general_eligibility": opportunity.general_eligibility,
        "eligible_degree_levels": opportunity.eligible_degree_levels,
        "eligible_nationalities": opportunity.eligible_nationalities,
        "international_eligibility": opportunity.international_eligibility,
        "is_recurring": opportunity.is_recurring,
        "status": opportunity.status,
        "source_url": opportunity.source_url,
        "professor_ids": [str(pid) for pid in professor_ids],
    }


def _cycle_audit_values(cycle: FundingCycle, university_ids: list[uuid.UUID]) -> dict[str, Any]:
    return {
        "funding_opportunity_id": cycle.funding_opportunity_id,
        "cycle_name": cycle.cycle_name,
        "academic_year": cycle.academic_year,
        "intake": cycle.intake,
        "application_open_date": cycle.application_open_date,
        "application_deadline": cycle.application_deadline,
        "start_date": cycle.start_date,
        "end_date": cycle.end_date,
        "amount_min": cycle.amount_min,
        "amount_max": cycle.amount_max,
        "currency": cycle.currency,
        "coverage_details": cycle.coverage_details,
        "eligibility_details": cycle.eligibility_details,
        "international_eligibility": cycle.international_eligibility,
        "recruitment_status": cycle.recruitment_status,
        "application_url": cycle.application_url,
        "source_url": cycle.source_url,
        "status": cycle.status,
        "university_ids": [str(uid) for uid in university_ids],
    }


def list_opportunities(
    db: Session,
    *,
    q: str | None,
    funding_type: FundingType | None,
    status: OpportunityStatus | None,
    verification_status: VerificationStatus | None,
    international_eligibility: Any,
    limit: int,
    offset: int,
) -> tuple[list[FundingOpportunity], int]:
    filters: list[ColumnElement[bool]] = []
    if q:
        filters.append(FundingOpportunity.title.ilike(f"%{q}%"))
    if funding_type is not None:
        filters.append(FundingOpportunity.funding_type == funding_type)
    if status is not None:
        filters.append(FundingOpportunity.status == status)
    if verification_status is not None:
        filters.append(FundingOpportunity.verification_status == verification_status)
    if international_eligibility is not None:
        filters.append(FundingOpportunity.international_eligibility == international_eligibility)
    total = db.scalar(select(func.count()).select_from(FundingOpportunity).where(*filters)) or 0
    items = list(
        db.scalars(
            select(FundingOpportunity)
            .where(*filters)
            .order_by(FundingOpportunity.title.asc(), FundingOpportunity.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def get_opportunity_detail(db: Session, opportunity_id: uuid.UUID) -> FundingOpportunityDetail:
    opportunity = _get_opportunity(db, opportunity_id)
    cycles = list(
        db.scalars(
            select(FundingCycle)
            .where(FundingCycle.funding_opportunity_id == opportunity.id)
            .order_by(FundingCycle.created_at.asc(), FundingCycle.id.asc())
        ).all()
    )
    universities = list(
        db.scalars(
            select(University)
            .join(
                FundingCycleUniversity,
                FundingCycleUniversity.university_id == University.id,
            )
            .join(FundingCycle, FundingCycle.id == FundingCycleUniversity.funding_cycle_id)
            .where(FundingCycle.funding_opportunity_id == opportunity.id)
            .distinct()
            .order_by(University.name.asc(), University.id.asc())
        ).all()
    )
    professors = list(
        db.scalars(
            select(Professor)
            .join(
                FundingOpportunityProfessor,
                FundingOpportunityProfessor.professor_id == Professor.id,
            )
            .where(FundingOpportunityProfessor.funding_opportunity_id == opportunity.id)
            .order_by(Professor.full_name.asc(), Professor.id.asc())
        ).all()
    )
    base = FundingOpportunityRead.model_validate(opportunity).model_dump()
    return FundingOpportunityDetail(
        **base,
        cycles=[_cycle_to_read(db, cycle) for cycle in cycles],
        universities=[LinkedUniversityRead.model_validate(uni) for uni in universities],
        professors=[LinkedProfessorRead.model_validate(prof) for prof in professors],
    )


def create_opportunity(
    db: Session, admin: User, payload: FundingOpportunityCreate
) -> FundingOpportunity:
    professor_ids = _validate_professor_ids(db, payload.professor_ids)
    if payload.funding_type is _SUPERVISOR_TYPE:
        if not professor_ids:
            raise ValidationError(
                "supervisor_funded_position opportunities require at least one professor_id",
                code="professor_required",
            )
    elif professor_ids:
        raise ValidationError(
            "Only supervisor_funded_position opportunities may link professors",
            code="invalid_professor_link",
        )

    if payload.slug is not None:
        if _opportunity_slug_exists(db, payload.slug):
            raise ConflictError("A funding opportunity with this slug already exists")
        slug = payload.slug
    else:
        slug = _generate_unique_slug(db, payload.title)

    opportunity = FundingOpportunity(
        title=payload.title.strip(),
        slug=slug,
        description=payload.description,
        funding_type=payload.funding_type,
        funding_coverage=payload.funding_coverage,
        provider_name=payload.provider_name,
        provider_type=payload.provider_type,
        official_url=payload.official_url,
        general_eligibility=payload.general_eligibility,
        eligible_degree_levels=payload.eligible_degree_levels,
        eligible_nationalities=payload.eligible_nationalities,
        international_eligibility=payload.international_eligibility,
        is_recurring=payload.is_recurring,
        status=OpportunityStatus.DRAFT,
        source_url=payload.source_url,
        verification_status=VerificationStatus.UNVERIFIED,
    )
    db.add(opportunity)
    try:
        db.flush()
        _replace_opportunity_professors(db, opportunity.id, professor_ids)
        record_audit(
            db,
            admin,
            "create",
            "funding_opportunity",
            opportunity.id,
            create_changes(_opportunity_audit_values(opportunity, professor_ids)),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Funding opportunity conflicts with an existing record") from exc
    db.refresh(opportunity)
    return opportunity


def update_opportunity(
    db: Session,
    admin: User,
    opportunity_id: uuid.UUID,
    payload: FundingOpportunityUpdate,
) -> FundingOpportunity:
    opportunity = _get_opportunity(db, opportunity_id)
    updates: dict[str, Any] = payload.model_dump(exclude_unset=True)
    professor_ids_supplied = "professor_ids" in updates
    supplied_professor_ids = updates.pop("professor_ids", None)

    for non_null_field in (
        "title",
        "slug",
        "funding_type",
        "international_eligibility",
        "is_recurring",
    ):
        if non_null_field in updates and updates[non_null_field] is None:
            raise ValidationError(f"{non_null_field} cannot be null")
    if "title" in updates:
        updates["title"] = updates["title"].strip()
    if "slug" in updates and _opportunity_slug_exists(
        db, updates["slug"], exclude_id=opportunity.id
    ):
        raise ConflictError("A funding opportunity with this slug already exists")

    existing_professor_ids = _opportunity_professor_ids(db, opportunity.id)
    if professor_ids_supplied:
        if supplied_professor_ids is None:
            raise ValidationError("professor_ids cannot be null")
        desired_professor_ids = _validate_professor_ids(db, supplied_professor_ids)
    else:
        desired_professor_ids = existing_professor_ids

    resulting_type = updates.get("funding_type", opportunity.funding_type)
    if resulting_type is _SUPERVISOR_TYPE:
        if not desired_professor_ids:
            if professor_ids_supplied and existing_professor_ids:
                raise ConflictError(
                    "Cannot remove the last linked professor from a supervisor_funded_position "
                    "opportunity",
                    code="last_professor",
                )
            raise ValidationError(
                "supervisor_funded_position opportunities require at least one professor_id",
                code="professor_required",
            )
    elif desired_professor_ids:
        raise ValidationError(
            "Only supervisor_funded_position opportunities may link professors",
            code="invalid_professor_link",
        )

    changes = snapshot_changes(opportunity, updates)
    if professor_ids_supplied and desired_professor_ids != existing_professor_ids:
        _replace_opportunity_professors(db, opportunity.id, desired_professor_ids)
        changes["professor_ids"] = {
            "from": [str(pid) for pid in existing_professor_ids],
            "to": [str(pid) for pid in desired_professor_ids],
        }
    record_audit(db, admin, "update", "funding_opportunity", opportunity.id, changes or None)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Funding opportunity conflicts with an existing record") from exc
    db.refresh(opportunity)
    return opportunity


def publish_opportunity(db: Session, admin: User, opportunity_id: uuid.UUID) -> FundingOpportunity:
    opportunity = _get_opportunity(db, opportunity_id)
    failures: list[str] = []
    failed_fields: list[str] = []
    if opportunity.verification_status is not VerificationStatus.VERIFIED:
        failures.append(
            "verification_status must be 'verified' "
            f"(currently '{opportunity.verification_status.value}')"
        )
        failed_fields.append("verification_status")
    if opportunity.verified_at is None:
        failures.append("verified_at is required")
        failed_fields.append("verified_at")
    if not opportunity.source_url:
        failures.append("source_url is required")
        failed_fields.append("source_url")
    if opportunity.funding_type is _SUPERVISOR_TYPE and not _opportunity_professor_ids(
        db, opportunity.id
    ):
        failures.append("at least one linked professor is required for supervisor_funded_position")
        failed_fields.append("professor_ids")
    if failures:
        raise ConflictError(
            f"Cannot publish: {'; '.join(failures)}",
            code="publish_blocked",
            details={
                "failed_conditions": failures,
                "missing_fields": failed_fields,
            },
        )
    changes: dict[str, dict[str, Any]] = {}
    if opportunity.status is not OpportunityStatus.PUBLISHED:
        changes["status"] = {
            "from": opportunity.status.value,
            "to": OpportunityStatus.PUBLISHED.value,
        }
        opportunity.status = OpportunityStatus.PUBLISHED
    record_audit(db, admin, "publish", "funding_opportunity", opportunity.id, changes or None)
    _commit_or_conflict(db, "Funding opportunity conflicts with an existing record")
    db.refresh(opportunity)
    return opportunity


def archive_opportunity(db: Session, admin: User, opportunity_id: uuid.UUID) -> FundingOpportunity:
    opportunity = _get_opportunity(db, opportunity_id)
    changes: dict[str, dict[str, Any]] = {}
    if opportunity.status is not OpportunityStatus.ARCHIVED:
        changes["status"] = {
            "from": opportunity.status.value,
            "to": OpportunityStatus.ARCHIVED.value,
        }
        opportunity.status = OpportunityStatus.ARCHIVED
    record_audit(db, admin, "archive", "funding_opportunity", opportunity.id, changes or None)
    _commit_or_conflict(db, "Funding opportunity conflicts with an existing record")
    db.refresh(opportunity)
    return opportunity


def list_cycles_for_opportunity(
    db: Session, opportunity_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[FundingCycle], int]:
    _get_opportunity(db, opportunity_id)
    total = (
        db.scalar(
            select(func.count())
            .select_from(FundingCycle)
            .where(FundingCycle.funding_opportunity_id == opportunity_id)
        )
        or 0
    )
    cycles = list(
        db.scalars(
            select(FundingCycle)
            .where(FundingCycle.funding_opportunity_id == opportunity_id)
            .order_by(FundingCycle.created_at.asc(), FundingCycle.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return cycles, total


def create_cycle(
    db: Session,
    admin: User,
    opportunity_id: uuid.UUID,
    payload: FundingCycleCreate,
) -> FundingCycle:
    opportunity = _get_opportunity(db, opportunity_id)
    university_ids = _validate_university_ids(db, payload.university_ids)
    if _cycle_duplicate_exists(db, opportunity.id, payload.cycle_name, payload.academic_year):
        raise ConflictError(
            _DUPLICATE_CYCLE_MESSAGE,
            code="duplicate_cycle",
        )
    values = payload.model_dump(exclude={"university_ids"})
    cycle = FundingCycle(
        funding_opportunity_id=opportunity.id,
        status=CycleStatus.UNKNOWN,
        verification_status=VerificationStatus.UNVERIFIED,
        **values,
    )
    db.add(cycle)
    try:
        db.flush()
        _replace_cycle_universities(db, cycle.id, university_ids)
        record_audit(
            db,
            admin,
            "create",
            "funding_cycle",
            cycle.id,
            create_changes(_cycle_audit_values(cycle, university_ids)),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            _DUPLICATE_CYCLE_MESSAGE,
            code="duplicate_cycle",
        ) from exc
    db.refresh(cycle)
    return cycle


def update_cycle(
    db: Session, admin: User, cycle_id: uuid.UUID, payload: FundingCycleUpdate
) -> FundingCycle:
    cycle = _get_cycle(db, cycle_id)
    updates: dict[str, Any] = payload.model_dump(exclude_unset=True)
    university_ids_supplied = "university_ids" in updates
    supplied_university_ids = updates.pop("university_ids", None)

    for non_null_field in ("status", "international_eligibility", "recruitment_status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise ValidationError(f"{non_null_field} cannot be null")
    if university_ids_supplied and supplied_university_ids is None:
        raise ValidationError("university_ids cannot be null")

    open_date = (
        updates["application_open_date"]
        if "application_open_date" in updates
        else cycle.application_open_date
    )
    deadline = (
        updates["application_deadline"]
        if "application_deadline" in updates
        else cycle.application_deadline
    )
    amount_min = updates["amount_min"] if "amount_min" in updates else cycle.amount_min
    amount_max = updates["amount_max"] if "amount_max" in updates else cycle.amount_max
    _validate_cycle_values(
        application_open_date=open_date,
        application_deadline=deadline,
        amount_min=amount_min,
        amount_max=amount_max,
    )

    cycle_name = updates["cycle_name"] if "cycle_name" in updates else cycle.cycle_name
    academic_year = updates["academic_year"] if "academic_year" in updates else cycle.academic_year
    if ("cycle_name" in updates or "academic_year" in updates) and _cycle_duplicate_exists(
        db,
        cycle.funding_opportunity_id,
        cycle_name,
        academic_year,
        exclude_id=cycle.id,
    ):
        raise ConflictError(
            _DUPLICATE_CYCLE_MESSAGE,
            code="duplicate_cycle",
        )

    changes = snapshot_changes(cycle, updates)
    if university_ids_supplied:
        new_university_ids = _validate_university_ids(db, supplied_university_ids or [])
        old_university_ids = _cycle_university_ids(db, cycle.id)
        if new_university_ids != old_university_ids:
            _replace_cycle_universities(db, cycle.id, new_university_ids)
            changes["university_ids"] = {
                "from": [str(uid) for uid in old_university_ids],
                "to": [str(uid) for uid in new_university_ids],
            }
    record_audit(db, admin, "update", "funding_cycle", cycle.id, changes or None)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            _DUPLICATE_CYCLE_MESSAGE,
            code="duplicate_cycle",
        ) from exc
    db.refresh(cycle)
    return cycle


def close_cycle(db: Session, admin: User, cycle_id: uuid.UUID) -> FundingCycle:
    cycle = _get_cycle(db, cycle_id)
    changes: dict[str, dict[str, Any]] = {}
    if cycle.status is not CycleStatus.CLOSED:
        changes["status"] = {"from": cycle.status.value, "to": CycleStatus.CLOSED.value}
        cycle.status = CycleStatus.CLOSED
    record_audit(db, admin, "close", "funding_cycle", cycle.id, changes or None)
    _commit_or_conflict(db, "Funding cycle conflicts with an existing record")
    db.refresh(cycle)
    return cycle


def read_cycle(db: Session, cycle: FundingCycle) -> FundingCycleRead:
    return _cycle_to_read(db, cycle)
