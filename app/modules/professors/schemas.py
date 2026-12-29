import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.enums import VerificationStatus
from app.modules.funding.models import OpportunityStatus
from app.modules.professors.models import RecruitmentStatus


def _validate_affiliation_dates(start_date: date | None, end_date: date | None) -> None:
    if start_date is not None and end_date is not None and end_date < start_date:
        raise ValueError("end_date must not be before start_date")


class ProfessorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    profile_url: str | None = None
    personal_website: str | None = None
    biography: str | None = None
    research_summary: str | None = None
    recruitment_status: RecruitmentStatus = RecruitmentStatus.UNKNOWN
    openalex_id: str | None = Field(default=None, max_length=255)
    research_areas: list[str] = Field(default_factory=list)


class ProfessorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    profile_url: str | None = None
    personal_website: str | None = None
    biography: str | None = None
    research_summary: str | None = None
    recruitment_status: RecruitmentStatus | None = None
    openalex_id: str | None = Field(default=None, max_length=255)
    research_areas: list[str] | None = None


class ProfessorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str | None
    profile_url: str | None
    personal_website: str | None
    biography: str | None
    research_summary: str | None
    recruitment_status: RecruitmentStatus
    recruitment_verified_at: datetime | None
    verification_status: VerificationStatus
    openalex_id: str | None
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime | None


class AffiliationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    university_id: uuid.UUID
    department: str | None = Field(default=None, max_length=255)
    position: str | None = Field(default=None, max_length=100)
    is_primary: bool = False
    start_date: date | None = None
    end_date: date | None = None
    profile_url: str | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "AffiliationCreate":
        _validate_affiliation_dates(self.start_date, self.end_date)
        return self


class AffiliationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    university_id: uuid.UUID | None = None
    department: str | None = Field(default=None, max_length=255)
    position: str | None = Field(default=None, max_length=100)
    is_primary: bool | None = None
    start_date: date | None = None
    end_date: date | None = None
    profile_url: str | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "AffiliationUpdate":
        if "start_date" in self.model_fields_set and "end_date" in self.model_fields_set:
            _validate_affiliation_dates(self.start_date, self.end_date)
        return self


class AffiliationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    professor_id: uuid.UUID
    university_id: uuid.UUID
    department: str | None
    position: str | None
    is_primary: bool
    start_date: date | None
    end_date: date | None
    profile_url: str | None
    created_at: datetime
    updated_at: datetime | None


class ResearchAreaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime


class AdvertisedPositionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    status: OpportunityStatus
    source_url: str | None
    verified_at: datetime | None


class ProfessorDetail(ProfessorRead):
    affiliations: list[AffiliationRead] = Field(default_factory=list)
    research_areas: list[ResearchAreaRead] = Field(default_factory=list)
    advertised_positions: list[AdvertisedPositionRead] = Field(default_factory=list)
