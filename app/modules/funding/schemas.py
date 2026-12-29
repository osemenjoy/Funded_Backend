import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.enums import VerificationStatus
from app.modules.funding.models import (
    CycleRecruitmentStatus,
    CycleStatus,
    FundingType,
    InternationalEligibility,
    OpportunityStatus,
)


def _validate_cycle_ranges(
    *,
    application_open_date: date | None,
    application_deadline: date | None,
    amount_min: Decimal | None,
    amount_max: Decimal | None,
) -> None:
    if (
        application_open_date is not None
        and application_deadline is not None
        and application_deadline < application_open_date
    ):
        raise ValueError("application_deadline must not be before application_open_date")
    if amount_min is not None and amount_max is not None and amount_min > amount_max:
        raise ValueError("amount_min must not be greater than amount_max")


class FundingOpportunityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    funding_type: FundingType
    funding_coverage: str | None = Field(default=None, max_length=100)
    provider_name: str | None = Field(default=None, max_length=255)
    provider_type: str | None = Field(default=None, max_length=100)
    official_url: str | None = None
    general_eligibility: str | None = None
    eligible_degree_levels: list[str] | None = None
    eligible_nationalities: list[str] | None = None
    international_eligibility: InternationalEligibility = InternationalEligibility.UNKNOWN
    is_recurring: bool = False
    source_url: str | None = None
    professor_ids: list[uuid.UUID] = Field(default_factory=list)


class FundingOpportunityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    funding_type: FundingType | None = None
    funding_coverage: str | None = Field(default=None, max_length=100)
    provider_name: str | None = Field(default=None, max_length=255)
    provider_type: str | None = Field(default=None, max_length=100)
    official_url: str | None = None
    general_eligibility: str | None = None
    eligible_degree_levels: list[str] | None = None
    eligible_nationalities: list[str] | None = None
    international_eligibility: InternationalEligibility | None = None
    is_recurring: bool | None = None
    source_url: str | None = None
    professor_ids: list[uuid.UUID] | None = None


class FundingOpportunityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    description: str | None
    funding_type: FundingType
    funding_coverage: str | None
    provider_name: str | None
    provider_type: str | None
    official_url: str | None
    general_eligibility: str | None
    eligible_degree_levels: list[str] | None
    eligible_nationalities: list[str] | None
    international_eligibility: InternationalEligibility
    is_recurring: bool
    status: OpportunityStatus
    source_url: str | None
    verification_status: VerificationStatus
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime | None


class FundingCycleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycle_name: str | None = Field(default=None, max_length=150)
    academic_year: str | None = Field(default=None, max_length=20)
    intake: str | None = Field(default=None, max_length=100)
    application_open_date: date | None = None
    application_deadline: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    currency: str | None = Field(default=None, max_length=3)
    coverage_details: str | None = None
    eligibility_details: str | None = None
    international_eligibility: InternationalEligibility = InternationalEligibility.UNKNOWN
    recruitment_status: CycleRecruitmentStatus = CycleRecruitmentStatus.UNKNOWN
    application_url: str | None = None
    source_url: str | None = None
    university_ids: list[uuid.UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_ranges(self) -> "FundingCycleCreate":
        _validate_cycle_ranges(
            application_open_date=self.application_open_date,
            application_deadline=self.application_deadline,
            amount_min=self.amount_min,
            amount_max=self.amount_max,
        )
        return self


class FundingCycleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycle_name: str | None = Field(default=None, max_length=150)
    academic_year: str | None = Field(default=None, max_length=20)
    intake: str | None = Field(default=None, max_length=100)
    application_open_date: date | None = None
    application_deadline: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    currency: str | None = Field(default=None, max_length=3)
    coverage_details: str | None = None
    eligibility_details: str | None = None
    international_eligibility: InternationalEligibility | None = None
    recruitment_status: CycleRecruitmentStatus | None = None
    application_url: str | None = None
    source_url: str | None = None
    status: CycleStatus | None = None
    university_ids: list[uuid.UUID] | None = None

    @model_validator(mode="after")
    def validate_ranges(self) -> "FundingCycleUpdate":
        fields = self.model_fields_set
        if "application_open_date" in fields and "application_deadline" in fields:
            _validate_cycle_ranges(
                application_open_date=self.application_open_date,
                application_deadline=self.application_deadline,
                amount_min=None,
                amount_max=None,
            )
        if "amount_min" in fields and "amount_max" in fields:
            _validate_cycle_ranges(
                application_open_date=None,
                application_deadline=None,
                amount_min=self.amount_min,
                amount_max=self.amount_max,
            )
        return self


class FundingCycleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    funding_opportunity_id: uuid.UUID
    cycle_name: str | None
    academic_year: str | None
    intake: str | None
    application_open_date: date | None
    application_deadline: date | None
    start_date: date | None
    end_date: date | None
    amount_min: Decimal | None
    amount_max: Decimal | None
    currency: str | None
    coverage_details: str | None
    eligibility_details: str | None
    international_eligibility: InternationalEligibility
    recruitment_status: CycleRecruitmentStatus
    application_url: str | None
    source_url: str | None
    status: CycleStatus
    verification_status: VerificationStatus
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime | None
    university_ids: list[uuid.UUID] = Field(default_factory=list)


class LinkedUniversityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    country: str
    province: str | None


class LinkedProfessorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str | None


class FundingOpportunityDetail(FundingOpportunityRead):
    cycles: list[FundingCycleRead] = Field(default_factory=list)
    universities: list[LinkedUniversityRead] = Field(default_factory=list)
    professors: list[LinkedProfessorRead] = Field(default_factory=list)
