import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.enums import VerificationStatus
from app.core.pagination import Pagination, pagination_params
from app.core.schemas import Page
from app.modules.auth.dependencies import get_current_admin
from app.modules.auth.models import User
from app.modules.verification import service
from app.modules.verification.models import VerificationMethod, VerificationTargetType
from app.modules.verification.schemas import (
    VerificationCreate,
    VerificationHistoryRead,
    VerificationQueueItem,
    VerificationResponse,
)

router = APIRouter()


@router.post(
    "/verifications",
    response_model=VerificationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_verification(
    payload: VerificationCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> VerificationResponse:
    history = service.record_verification(
        db,
        admin,
        payload.target_type,
        payload.target_id,
        payload.status,
        VerificationMethod.MANUAL,
        payload.evidence_url,
        payload.notes,
    )
    target = service.get_target(db, payload.target_type, payload.target_id)
    return VerificationResponse(
        history=service.verification_history_to_read(history),
        verification_status=target.verification_status,
        verified_at=target.verified_at,
    )


@router.get("/verifications", response_model=Page[VerificationHistoryRead])
def list_verifications(
    target_type: VerificationTargetType | None = Query(default=None),
    target_id: uuid.UUID | None = Query(default=None),
    status_filter: VerificationStatus | None = Query(default=None, alias="status"),
    verified_by: uuid.UUID | None = Query(default=None),
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[VerificationHistoryRead]:
    rows, total = service.list_verification_history(
        db,
        target_type=target_type,
        target_id=target_id,
        status=status_filter,
        verified_by=verified_by,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[VerificationHistoryRead](
        items=[service.verification_history_to_read(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/verification-queue", response_model=Page[VerificationQueueItem])
def get_verification_queue(
    target_type: VerificationTargetType | None = Query(default=None),
    status_filter: VerificationStatus | None = Query(default=None, alias="status"),
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[VerificationQueueItem]:
    entries, total = service.list_verification_queue(
        db,
        target_type=target_type,
        status=status_filter,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[VerificationQueueItem](
        items=[
            VerificationQueueItem(
                target_type=entry.target_type,
                id=entry.id,
                display_name=entry.display_name,
                verification_status=entry.verification_status,
                verified_at=entry.verified_at,
                age_days=entry.age_days,
            )
            for entry in entries
        ],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )
