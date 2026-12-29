import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.enums import VerificationStatus
from app.core.pagination import Pagination, pagination_params
from app.core.schemas import Page
from app.modules.auth.dependencies import get_current_admin
from app.modules.auth.models import User
from app.modules.funding import service
from app.modules.funding.models import (
    FundingType,
    InternationalEligibility,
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
)

router = APIRouter()


@router.get("/funding-opportunities", response_model=Page[FundingOpportunityRead])
def list_opportunities(
    q: str | None = Query(default=None),
    funding_type: FundingType | None = Query(default=None),
    status_filter: OpportunityStatus | None = Query(default=None, alias="status"),
    verification_status: VerificationStatus | None = Query(default=None),
    international_eligibility: InternationalEligibility | None = Query(default=None),
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[FundingOpportunityRead]:
    items, total = service.list_opportunities(
        db,
        q=q,
        funding_type=funding_type,
        status=status_filter,
        verification_status=verification_status,
        international_eligibility=international_eligibility,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[FundingOpportunityRead](
        items=[FundingOpportunityRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "/funding-opportunities",
    response_model=FundingOpportunityRead,
    status_code=status.HTTP_201_CREATED,
)
def create_opportunity(
    payload: FundingOpportunityCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingOpportunityRead:
    opportunity = service.create_opportunity(db, admin, payload)
    return FundingOpportunityRead.model_validate(opportunity)


@router.get(
    "/funding-opportunities/{opportunity_id}",
    response_model=FundingOpportunityDetail,
)
def get_opportunity(
    opportunity_id: uuid.UUID, db: Session = Depends(get_db)
) -> FundingOpportunityDetail:
    return service.get_opportunity_detail(db, opportunity_id)


@router.patch(
    "/funding-opportunities/{opportunity_id}",
    response_model=FundingOpportunityRead,
)
def update_opportunity(
    opportunity_id: uuid.UUID,
    payload: FundingOpportunityUpdate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingOpportunityRead:
    opportunity = service.update_opportunity(db, admin, opportunity_id, payload)
    return FundingOpportunityRead.model_validate(opportunity)


@router.post(
    "/funding-opportunities/{opportunity_id}/publish",
    response_model=FundingOpportunityRead,
)
def publish_opportunity(
    opportunity_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingOpportunityRead:
    opportunity = service.publish_opportunity(db, admin, opportunity_id)
    return FundingOpportunityRead.model_validate(opportunity)


@router.post(
    "/funding-opportunities/{opportunity_id}/archive",
    response_model=FundingOpportunityRead,
)
def archive_opportunity(
    opportunity_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingOpportunityRead:
    opportunity = service.archive_opportunity(db, admin, opportunity_id)
    return FundingOpportunityRead.model_validate(opportunity)


@router.get(
    "/funding-opportunities/{opportunity_id}/cycles",
    response_model=Page[FundingCycleRead],
)
def list_cycles(
    opportunity_id: uuid.UUID,
    pagination: Pagination = Depends(pagination_params),
    db: Session = Depends(get_db),
) -> Page[FundingCycleRead]:
    cycles, total = service.list_cycles_for_opportunity(
        db, opportunity_id, limit=pagination.limit, offset=pagination.offset
    )
    return Page[FundingCycleRead](
        items=[service.read_cycle(db, cycle) for cycle in cycles],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "/funding-opportunities/{opportunity_id}/cycles",
    response_model=FundingCycleRead,
    status_code=status.HTTP_201_CREATED,
)
def create_cycle(
    opportunity_id: uuid.UUID,
    payload: FundingCycleCreate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingCycleRead:
    cycle = service.create_cycle(db, admin, opportunity_id, payload)
    return service.read_cycle(db, cycle)


@router.patch("/funding-cycles/{cycle_id}", response_model=FundingCycleRead)
def update_cycle(
    cycle_id: uuid.UUID,
    payload: FundingCycleUpdate,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingCycleRead:
    cycle = service.update_cycle(db, admin, cycle_id, payload)
    return service.read_cycle(db, cycle)


@router.post("/funding-cycles/{cycle_id}/close", response_model=FundingCycleRead)
def close_cycle(
    cycle_id: uuid.UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FundingCycleRead:
    cycle = service.close_cycle(db, admin, cycle_id)
    return service.read_cycle(db, cycle)
