import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.pagination import Pagination, pagination_params
from app.core.schemas import Page
from app.modules.auth.dependencies import get_current_admin
from app.modules.auth.models import User
from app.modules.universities import service
from app.modules.universities.schemas import UniversityCreate, UniversityRead, UniversityUpdate

router = APIRouter()


@router.get("", response_model=Page[UniversityRead])
def list_universities(
    q: str | None = Query(default=None),
    province: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[UniversityRead]:
    items, total = service.list_universities(
        db,
        q=q,
        province=province,
        is_active=is_active,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[UniversityRead](
        items=[UniversityRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=UniversityRead, status_code=status.HTTP_201_CREATED)
def create_university(
    payload: UniversityCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> UniversityRead:
    return UniversityRead.model_validate(service.create_university(db, admin, payload))


@router.get("/{university_id}", response_model=UniversityRead)
def get_university(university_id: uuid.UUID, db: Session = Depends(get_db)) -> UniversityRead:
    return UniversityRead.model_validate(service.get_university(db, university_id))


@router.patch("/{university_id}", response_model=UniversityRead)
def update_university(
    university_id: uuid.UUID,
    payload: UniversityUpdate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> UniversityRead:
    return UniversityRead.model_validate(
        service.update_university(db, admin, university_id, payload)
    )


@router.post("/{university_id}/deactivate", response_model=UniversityRead)
def deactivate_university(
    university_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> UniversityRead:
    return UniversityRead.model_validate(
        service.set_university_active(db, admin, university_id, is_active=False)
    )


@router.post("/{university_id}/activate", response_model=UniversityRead)
def activate_university(
    university_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> UniversityRead:
    return UniversityRead.model_validate(
        service.set_university_active(db, admin, university_id, is_active=True)
    )
