import uuid
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.time import utcnow
from app.modules.admin.audit import create_changes, record_audit, snapshot_changes
from app.modules.auth.models import User
from app.modules.funding.models import (
    FundingOpportunity,
    FundingOpportunityProfessor,
    FundingType,
)
from app.modules.professors.models import (
    Professor,
    ProfessorAffiliation,
    ProfessorResearchArea,
    RecruitmentStatus,
    ResearchArea,
)
from app.modules.professors.schemas import (
    AdvertisedPositionRead,
    AffiliationCreate,
    AffiliationRead,
    AffiliationUpdate,
    ProfessorCreate,
    ProfessorDetail,
    ProfessorRead,
    ProfessorUpdate,
    ResearchAreaRead,
)
from app.modules.universities.models import University

_SUPERVISOR_TYPE = FundingType.SUPERVISOR_FUNDED_POSITION


def _commit_or_conflict(db: Session, message: str, code: str = "integrity_error") -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message, code=code) from exc


def _get_professor(db: Session, professor_id: uuid.UUID) -> Professor:
    professor = db.get(Professor, professor_id)
    if professor is None:
        raise NotFoundError("Professor not found")
    return professor


def _get_university(db: Session, university_id: uuid.UUID) -> University:
    university = db.get(University, university_id)
    if university is None:
        raise NotFoundError("University not found")
    return university


def _get_opportunity(db: Session, opportunity_id: uuid.UUID) -> FundingOpportunity:
    opportunity = db.get(FundingOpportunity, opportunity_id)
    if opportunity is None:
        raise NotFoundError("Funding opportunity not found")
    return opportunity


def _get_affiliation(
    db: Session, professor_id: uuid.UUID, affiliation_id: uuid.UUID
) -> ProfessorAffiliation:
    affiliation = db.get(ProfessorAffiliation, affiliation_id)
    if affiliation is None or affiliation.professor_id != professor_id:
        raise NotFoundError("Affiliation not found")
    return affiliation


def _research_area_names(db: Session, professor_id: uuid.UUID) -> list[str]:
    return sorted(
        db.scalars(
            select(ResearchArea.name)
            .join(
                ProfessorResearchArea,
                ProfessorResearchArea.research_area_id == ResearchArea.id,
            )
            .where(ProfessorResearchArea.professor_id == professor_id)
        ).all()
    )


def _set_research_areas(
    db: Session, professor_id: uuid.UUID, names: list[str]
) -> tuple[list[str], list[str]]:
    old_names = _research_area_names(db, professor_id)
    normalized: dict[str, str] = {}
    for raw_name in names:
        name = raw_name.strip()
        if not name:
            raise ValidationError(
                "Research area names must not be blank", code="invalid_research_area"
            )
        normalized.setdefault(name.lower(), name)

    areas: list[ResearchArea] = []
    for key, name in normalized.items():
        area = db.scalar(select(ResearchArea).where(func.lower(ResearchArea.name) == key))
        if area is None:
            area = ResearchArea(name=name)
            db.add(area)
            db.flush()
        areas.append(area)

    new_names = sorted(area.name for area in areas)
    if old_names != new_names:
        db.execute(
            delete(ProfessorResearchArea).where(ProfessorResearchArea.professor_id == professor_id)
        )
        for area in areas:
            db.add(ProfessorResearchArea(professor_id=professor_id, research_area_id=area.id))
    return old_names, new_names


def _has_linked_supervisor_position_with_source(db: Session, professor_id: uuid.UUID) -> bool:
    statement = (
        select(FundingOpportunity.id)
        .join(
            FundingOpportunityProfessor,
            FundingOpportunityProfessor.funding_opportunity_id == FundingOpportunity.id,
        )
        .where(
            FundingOpportunityProfessor.professor_id == professor_id,
            FundingOpportunity.funding_type == _SUPERVISOR_TYPE,
            FundingOpportunity.source_url.is_not(None),
            FundingOpportunity.source_url != "",
        )
        .limit(1)
    )
    return db.scalar(statement) is not None


def _position_ids(db: Session, professor_id: uuid.UUID) -> list[str]:
    ids = db.scalars(
        select(FundingOpportunityProfessor.funding_opportunity_id).where(
            FundingOpportunityProfessor.professor_id == professor_id
        )
    ).all()
    return sorted(str(opportunity_id) for opportunity_id in ids)


def _validate_affiliation_dates(start_date: date | None, end_date: date | None) -> None:
    if start_date is not None and end_date is not None and end_date < start_date:
        raise ValidationError(
            "end_date must not be before start_date",
            code="invalid_affiliation_dates",
        )


def _ensure_unique_affiliation(
    db: Session,
    professor_id: uuid.UUID,
    university_id: uuid.UUID,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    query = select(ProfessorAffiliation.id).where(
        ProfessorAffiliation.professor_id == professor_id,
        ProfessorAffiliation.university_id == university_id,
    )
    if exclude_id is not None:
        query = query.where(ProfessorAffiliation.id != exclude_id)
    if db.scalar(query) is not None:
        raise ConflictError(
            "Professor already has an affiliation with this university",
            code="duplicate_affiliation",
        )


def _ensure_single_primary(
    db: Session,
    professor_id: uuid.UUID,
    is_primary: bool,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    if not is_primary:
        return
    query = select(ProfessorAffiliation.id).where(
        ProfessorAffiliation.professor_id == professor_id,
        ProfessorAffiliation.is_primary.is_(True),
    )
    if exclude_id is not None:
        query = query.where(ProfessorAffiliation.id != exclude_id)
    if db.scalar(query) is not None:
        raise ConflictError(
            "Professor already has a primary affiliation", code="primary_affiliation_conflict"
        )


def list_professors(
    db: Session,
    *,
    q: str | None,
    university_id: uuid.UUID | None,
    research_area: str | None,
    recruitment_status: RecruitmentStatus | None,
    verification_status: VerificationStatus | None,
    limit: int,
    offset: int,
) -> tuple[list[Professor], int]:
    filters: list[ColumnElement[bool]] = []
    if q:
        pattern = f"%{q}%"
        filters.append(or_(Professor.full_name.ilike(pattern), Professor.email.ilike(pattern)))
    if university_id is not None:
        filters.append(
            exists(
                select(1)
                .select_from(ProfessorAffiliation)
                .where(
                    ProfessorAffiliation.professor_id == Professor.id,
                    ProfessorAffiliation.university_id == university_id,
                )
            )
        )
    if research_area:
        filters.append(
            exists(
                select(1)
                .select_from(ProfessorResearchArea)
                .join(
                    ResearchArea,
                    ResearchArea.id == ProfessorResearchArea.research_area_id,
                )
                .where(
                    ProfessorResearchArea.professor_id == Professor.id,
                    func.lower(ResearchArea.name) == research_area.lower(),
                )
            )
        )
    if recruitment_status is not None:
        filters.append(Professor.recruitment_status == recruitment_status)
    if verification_status is not None:
        filters.append(Professor.verification_status == verification_status)

    total = db.scalar(select(func.count()).select_from(Professor).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Professor)
            .where(*filters)
            .order_by(Professor.full_name.asc(), Professor.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, total


def get_professor_detail(db: Session, professor_id: uuid.UUID) -> ProfessorDetail:
    professor = _get_professor(db, professor_id)
    affiliations = list(
        db.scalars(
            select(ProfessorAffiliation)
            .where(ProfessorAffiliation.professor_id == professor.id)
            .order_by(
                ProfessorAffiliation.is_primary.desc(),
                ProfessorAffiliation.created_at.asc(),
                ProfessorAffiliation.id.asc(),
            )
        ).all()
    )
    research_areas = list(
        db.scalars(
            select(ResearchArea)
            .join(
                ProfessorResearchArea,
                ProfessorResearchArea.research_area_id == ResearchArea.id,
            )
            .where(ProfessorResearchArea.professor_id == professor.id)
            .order_by(ResearchArea.name.asc(), ResearchArea.id.asc())
        ).all()
    )
    positions = list(
        db.scalars(
            select(FundingOpportunity)
            .join(
                FundingOpportunityProfessor,
                FundingOpportunityProfessor.funding_opportunity_id == FundingOpportunity.id,
            )
            .where(FundingOpportunityProfessor.professor_id == professor.id)
            .order_by(FundingOpportunity.title.asc(), FundingOpportunity.id.asc())
        ).all()
    )
    base = ProfessorRead.model_validate(professor).model_dump()
    return ProfessorDetail(
        **base,
        affiliations=[AffiliationRead.model_validate(item) for item in affiliations],
        research_areas=[ResearchAreaRead.model_validate(item) for item in research_areas],
        advertised_positions=[AdvertisedPositionRead.model_validate(item) for item in positions],
    )


def create_professor(db: Session, admin: User, payload: ProfessorCreate) -> Professor:
    if payload.recruitment_status is RecruitmentStatus.EXPLICITLY_RECRUITING:
        raise ValidationError(
            "Cannot set recruitment_status to explicitly_recruiting without at least one "
            "linked supervisor_funded_position that has a source_url",
            code="recruitment_requirement_not_met",
        )
    recruitment_status_provided = "recruitment_status" in payload.model_fields_set
    professor = Professor(
        full_name=payload.full_name.strip(),
        email=payload.email,
        profile_url=payload.profile_url,
        personal_website=payload.personal_website,
        biography=payload.biography,
        research_summary=payload.research_summary,
        recruitment_status=payload.recruitment_status,
        recruitment_verified_at=utcnow() if recruitment_status_provided else None,
        openalex_id=payload.openalex_id,
        verification_status=VerificationStatus.UNVERIFIED,
    )
    db.add(professor)
    try:
        db.flush()
        _, new_areas = _set_research_areas(db, professor.id, payload.research_areas)
        record_audit(
            db,
            admin,
            "create",
            "professor",
            professor.id,
            create_changes(
                {
                    "full_name": professor.full_name,
                    "email": professor.email,
                    "profile_url": professor.profile_url,
                    "personal_website": professor.personal_website,
                    "biography": professor.biography,
                    "research_summary": professor.research_summary,
                    "recruitment_status": professor.recruitment_status,
                    "recruitment_verified_at": professor.recruitment_verified_at,
                    "openalex_id": professor.openalex_id,
                    "research_areas": new_areas,
                }
            ),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Professor conflicts with an existing record") from exc
    db.refresh(professor)
    return professor


def update_professor(
    db: Session, admin: User, professor_id: uuid.UUID, payload: ProfessorUpdate
) -> Professor:
    professor = _get_professor(db, professor_id)
    updates: dict[str, Any] = payload.model_dump(exclude_unset=True)
    areas_supplied = "research_areas" in updates
    supplied_areas = updates.pop("research_areas", None)

    for non_null_field in ("full_name", "recruitment_status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise ValidationError(f"{non_null_field} cannot be null")
    if "full_name" in updates:
        updates["full_name"] = updates["full_name"].strip()
    if areas_supplied and supplied_areas is None:
        raise ValidationError("research_areas cannot be null")

    changes: dict[str, dict[str, Any]] = {}
    if "recruitment_status" in updates:
        new_status = updates["recruitment_status"]
        if new_status is RecruitmentStatus.EXPLICITLY_RECRUITING:
            if not _has_linked_supervisor_position_with_source(db, professor.id):
                raise ValidationError(
                    "Cannot set recruitment_status to explicitly_recruiting without at least one "
                    "linked supervisor_funded_position that has a source_url",
                    code="recruitment_requirement_not_met",
                )
        if new_status != professor.recruitment_status:
            now = utcnow()
            changes["recruitment_status"] = {
                "from": professor.recruitment_status.value,
                "to": new_status.value,
            }
            changes["recruitment_verified_at"] = {
                "from": professor.recruitment_verified_at.isoformat()
                if professor.recruitment_verified_at is not None
                else None,
                "to": now.isoformat(),
            }
            professor.recruitment_status = new_status
            professor.recruitment_verified_at = now
            updates.pop("recruitment_status")

    changes.update(snapshot_changes(professor, updates))

    if areas_supplied:
        old_names, new_names = _set_research_areas(db, professor.id, supplied_areas or [])
        if old_names != new_names:
            changes["research_areas"] = {"from": old_names, "to": new_names}

    record_audit(db, admin, "update", "professor", professor.id, changes or None)
    _commit_or_conflict(db, "Professor conflicts with an existing record")
    db.refresh(professor)
    return professor


def add_affiliation(
    db: Session, admin: User, professor_id: uuid.UUID, payload: AffiliationCreate
) -> ProfessorAffiliation:
    _get_professor(db, professor_id)
    _get_university(db, payload.university_id)
    _validate_affiliation_dates(payload.start_date, payload.end_date)
    _ensure_unique_affiliation(db, professor_id, payload.university_id)
    _ensure_single_primary(db, professor_id, payload.is_primary)

    affiliation = ProfessorAffiliation(
        professor_id=professor_id,
        university_id=payload.university_id,
        department=payload.department,
        position=payload.position,
        is_primary=payload.is_primary,
        start_date=payload.start_date,
        end_date=payload.end_date,
        profile_url=payload.profile_url,
    )
    db.add(affiliation)
    try:
        db.flush()
        record_audit(
            db,
            admin,
            "add_affiliation",
            "professor",
            professor_id,
            {"affiliation_id": {"from": None, "to": str(affiliation.id)}},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Affiliation conflicts with an existing record") from exc
    db.refresh(affiliation)
    return affiliation


def update_affiliation(
    db: Session,
    admin: User,
    professor_id: uuid.UUID,
    affiliation_id: uuid.UUID,
    payload: AffiliationUpdate,
) -> ProfessorAffiliation:
    affiliation = _get_affiliation(db, professor_id, affiliation_id)
    updates: dict[str, Any] = payload.model_dump(exclude_unset=True)

    if "university_id" in updates:
        if updates["university_id"] is None:
            raise ValidationError("university_id cannot be null")
        _get_university(db, updates["university_id"])
        _ensure_unique_affiliation(
            db, professor_id, updates["university_id"], exclude_id=affiliation.id
        )
    if "is_primary" in updates:
        if updates["is_primary"] is None:
            raise ValidationError("is_primary cannot be null")
        _ensure_single_primary(
            db,
            professor_id,
            bool(updates["is_primary"]),
            exclude_id=affiliation.id,
        )

    start_date = updates["start_date"] if "start_date" in updates else affiliation.start_date
    end_date = updates["end_date"] if "end_date" in updates else affiliation.end_date
    _validate_affiliation_dates(start_date, end_date)

    changes = snapshot_changes(affiliation, updates)
    record_audit(db, admin, "update_affiliation", "professor", professor_id, changes or None)
    _commit_or_conflict(db, "Affiliation conflicts with an existing record")
    db.refresh(affiliation)
    return affiliation


def remove_affiliation(
    db: Session, admin: User, professor_id: uuid.UUID, affiliation_id: uuid.UUID
) -> None:
    affiliation = _get_affiliation(db, professor_id, affiliation_id)
    db.delete(affiliation)
    record_audit(
        db,
        admin,
        "remove_affiliation",
        "professor",
        professor_id,
        {"affiliation_id": {"from": str(affiliation_id), "to": None}},
    )
    _commit_or_conflict(db, "Affiliation conflicts with an existing record")


def link_position(
    db: Session, admin: User, professor_id: uuid.UUID, opportunity_id: uuid.UUID
) -> None:
    _get_professor(db, professor_id)
    opportunity = _get_opportunity(db, opportunity_id)
    if opportunity.funding_type is not _SUPERVISOR_TYPE:
        raise ValidationError(
            "Only supervisor_funded_position opportunities can be linked to professors",
            code="invalid_position_type",
        )
    existing = db.scalar(
        select(FundingOpportunityProfessor.professor_id).where(
            FundingOpportunityProfessor.professor_id == professor_id,
            FundingOpportunityProfessor.funding_opportunity_id == opportunity.id,
        )
    )
    if existing is not None:
        raise ConflictError(
            "Professor is already linked to this funding opportunity", code="position_exists"
        )
    old_ids = _position_ids(db, professor_id)
    db.add(
        FundingOpportunityProfessor(
            funding_opportunity_id=opportunity_id, professor_id=professor_id
        )
    )
    try:
        db.flush()
        record_audit(
            db,
            admin,
            "link_position",
            "professor",
            professor_id,
            {"position_ids": {"from": old_ids, "to": _position_ids(db, professor_id)}},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Position link conflicts with an existing record") from exc


def unlink_position(
    db: Session, admin: User, professor_id: uuid.UUID, opportunity_id: uuid.UUID
) -> None:
    professor = _get_professor(db, professor_id)
    _get_opportunity(db, opportunity_id)
    link = db.scalar(
        select(FundingOpportunityProfessor).where(
            FundingOpportunityProfessor.professor_id == professor_id,
            FundingOpportunityProfessor.funding_opportunity_id == opportunity_id,
        )
    )
    if link is None:
        raise NotFoundError("Professor is not linked to this funding opportunity")
    old_ids = _position_ids(db, professor_id)
    db.delete(link)
    db.flush()
    new_ids = _position_ids(db, professor_id)
    changes: dict[str, Any] = {"position_ids": {"from": old_ids, "to": new_ids}}

    if professor.recruitment_status is RecruitmentStatus.EXPLICITLY_RECRUITING and (
        not _has_linked_supervisor_position_with_source(db, professor_id)
    ):
        now = utcnow()
        changes["recruitment_status"] = {
            "from": RecruitmentStatus.EXPLICITLY_RECRUITING.value,
            "to": RecruitmentStatus.UNKNOWN.value,
        }
        changes["recruitment_verified_at"] = {
            "from": professor.recruitment_verified_at.isoformat()
            if professor.recruitment_verified_at is not None
            else None,
            "to": now.isoformat(),
        }
        professor.recruitment_status = RecruitmentStatus.UNKNOWN
        professor.recruitment_verified_at = now

    record_audit(db, admin, "unlink_position", "professor", professor_id, changes)
    _commit_or_conflict(db, "Position unlink conflicts with an existing record")
