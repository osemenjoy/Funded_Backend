import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import VerificationStatus
from app.modules.verification.models import (
    VerificationMethod,
    VerificationTargetType,
)


class VerificationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: VerificationTargetType
    target_id: uuid.UUID
    status: VerificationStatus
    evidence_url: str | None = None
    notes: str | None = None


class VerificationHistoryRead(BaseModel):
    id: uuid.UUID
    target_type: VerificationTargetType
    target_id: uuid.UUID
    funding_opportunity_id: uuid.UUID | None
    funding_cycle_id: uuid.UUID | None
    professor_id: uuid.UUID | None
    verification_status: VerificationStatus
    verification_method: VerificationMethod
    evidence_url: str | None
    notes: str | None
    verified_by: uuid.UUID | None
    verified_at: datetime
    created_at: datetime


class VerificationResponse(BaseModel):
    history: VerificationHistoryRead
    verification_status: VerificationStatus
    verified_at: datetime | None


class VerificationQueueItem(BaseModel):
    target_type: VerificationTargetType
    id: uuid.UUID
    display_name: str
    verification_status: VerificationStatus
    verified_at: datetime | None
    age_days: int = Field(ge=0)
