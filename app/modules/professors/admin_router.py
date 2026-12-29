import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.enums import VerificationStatus
from app.core.pagination import Pagination, pagination_params
from app.core.schemas import Page
from app.modules.auth.dependencies import get_current_admin
from app.modules.auth.models import User
from app.modules.professors import service
from app.modules.professors.models import RecruitmentStatus
from app.modules.professors.schemas import (
    AffiliationCreate,
    AffiliationRead,
    AffiliationUpdate,
    ProfessorCreate,
    ProfessorDetail,
    ProfessorRead,
    ProfessorUpdate,
)

router = APIRouter()


@router.get("", response_model=Page[ProfessorRead])
def list_professors(
    q: str | None = Query(default=None),
    university_id: uuid.UUID | None = Query(default=None),
    research_area: str | None = Query(default=None),
    recruitment_status: RecruitmentStatus | None = Query(default=None),
    verification_status: VerificationStatus | None = Query(default=None),
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[ProfessorRead]:
    items, total = service.list_professors(
        db,
        q=q,
        university_id=university_id,
        research_area=research_area,
        recruitment_status=recruitment_status,
        verification_status=verification_status,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[ProfessorRead](
        items=[ProfessorRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=ProfessorRead, status_code=status.HTTP_201_CREATED)
def create_professor(
    payload: ProfessorCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ProfessorRead:
    return ProfessorRead.model_validate(service.create_professor(db, admin, payload))


@router.get("/{professor_id}", response_model=ProfessorDetail)
def get_professor(professor_id: uuid.UUID, db: Session = Depends(get_db)) -> ProfessorDetail:
    return service.get_professor_detail(db, professor_id)


@router.patch("/{professor_id}", response_model=ProfessorRead)
def update_professor(
    professor_id: uuid.UUID,
    payload: ProfessorUpdate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ProfessorRead:
    return ProfessorRead.model_validate(service.update_professor(db, admin, professor_id, payload))


@router.post(
    "/{professor_id}/affiliations",
    response_model=AffiliationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_affiliation(
    professor_id: uuid.UUID,
    payload: AffiliationCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AffiliationRead:
    return AffiliationRead.model_validate(service.add_affiliation(db, admin, professor_id, payload))


@router.patch(
    "/{professor_id}/affiliations/{affiliation_id}",
    response_model=AffiliationRead,
)
def update_affiliation(
    professor_id: uuid.UUID,
    affiliation_id: uuid.UUID,
    payload: AffiliationUpdate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AffiliationRead:
    return AffiliationRead.model_validate(
        service.update_affiliation(db, admin, professor_id, affiliation_id, payload)
    )


@router.delete(
    "/{professor_id}/affiliations/{affiliation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_affiliation(
    professor_id: uuid.UUID,
    affiliation_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> Response:
    service.remove_affiliation(db, admin, professor_id, affiliation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{professor_id}/positions/{opportunity_id}",
    response_model=ProfessorDetail,
)
def link_position(
    professor_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ProfessorDetail:
    service.link_position(db, admin, professor_id, opportunity_id)
    return service.get_professor_detail(db, professor_id)


@router.delete(
    "/{professor_id}/positions/{opportunity_id}",
    response_model=ProfessorDetail,
)
def unlink_position(
    professor_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ProfessorDetail:
    service.unlink_position(db, admin, professor_id, opportunity_id)
    return service.get_professor_detail(db, professor_id)
