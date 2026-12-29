import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, enum_column_type
from app.core.enums import VerificationStatus
from app.core.time import utcnow


class FundingType(StrEnum):
    SCHOLARSHIP = "scholarship"
    BURSARY = "bursary"
    GRANT = "grant"
    STUDENTSHIP = "studentship"
    TUITION_WAIVER = "tuition_waiver"
    RA_SHIP = "ra_ship"
    TA_SHIP = "ta_ship"
    SUPERVISOR_FUNDED_POSITION = "supervisor_funded_position"
    DEPARTMENTAL_PACKAGE = "departmental_package"
    OTHER = "other"


class InternationalEligibility(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class OpportunityStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class CycleStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UPCOMING = "upcoming"
    UNKNOWN = "unknown"


class CycleRecruitmentStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class FundingOpportunity(Base):
    __tablename__ = "funding_opportunities"
    __table_args__ = (
        CheckConstraint(
            "status <> 'published' OR (source_url IS NOT NULL AND verified_at IS NOT NULL)",
            name="published_requires_verification",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    funding_type: Mapped[FundingType] = mapped_column(
        enum_column_type(FundingType, name="funding_type", length=100),
        nullable=False,
        index=True,
    )
    funding_coverage: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    official_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    general_eligibility: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligible_degree_levels: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    eligible_nationalities: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    international_eligibility: Mapped[InternationalEligibility] = mapped_column(
        enum_column_type(InternationalEligibility, name="international_eligibility"),
        nullable=False,
        default=InternationalEligibility.UNKNOWN,
        server_default="unknown",
        index=True,
    )
    is_recurring: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    status: Mapped[OpportunityStatus] = mapped_column(
        enum_column_type(OpportunityStatus, name="status"),
        nullable=False,
        default=OpportunityStatus.DRAFT,
        server_default="draft",
        index=True,
    )
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_column_type(VerificationStatus, name="verification_status"),
        nullable=False,
        default=VerificationStatus.UNVERIFIED,
        server_default="unverified",
        index=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
        onupdate=utcnow,
    )


class FundingCycle(Base):
    __tablename__ = "funding_cycles"
    __table_args__ = (
        UniqueConstraint(
            "funding_opportunity_id",
            "cycle_name",
            "academic_year",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "amount_min IS NULL OR amount_max IS NULL OR amount_min <= amount_max",
            name="amount_range",
        ),
        CheckConstraint(
            "application_open_date IS NULL "
            "OR application_deadline IS NULL "
            "OR application_open_date <= application_deadline",
            name="application_date_order",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    funding_opportunity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("funding_opportunities.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cycle_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    academic_year: Mapped[str | None] = mapped_column(String(20), nullable=True)
    intake: Mapped[str | None] = mapped_column(String(100), nullable=True)
    application_open_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    application_deadline: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount_min: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    amount_max: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    coverage_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligibility_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    international_eligibility: Mapped[InternationalEligibility] = mapped_column(
        enum_column_type(InternationalEligibility, name="international_eligibility"),
        nullable=False,
        default=InternationalEligibility.UNKNOWN,
        server_default="unknown",
        index=True,
    )
    recruitment_status: Mapped[CycleRecruitmentStatus] = mapped_column(
        enum_column_type(CycleRecruitmentStatus, name="recruitment_status"),
        nullable=False,
        default=CycleRecruitmentStatus.UNKNOWN,
        server_default="unknown",
        index=True,
    )
    application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[CycleStatus] = mapped_column(
        enum_column_type(CycleStatus, name="status"),
        nullable=False,
        default=CycleStatus.UNKNOWN,
        server_default="unknown",
        index=True,
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_column_type(VerificationStatus, name="verification_status"),
        nullable=False,
        default=VerificationStatus.UNVERIFIED,
        server_default="unverified",
        index=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        server_default=func.now(),
        onupdate=utcnow,
    )


class FundingOpportunityProfessor(Base):
    __tablename__ = "funding_opportunity_professors"

    funding_opportunity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("funding_opportunities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    professor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("professors.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FundingCycleUniversity(Base):
    __tablename__ = "funding_cycle_universities"

    funding_cycle_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("funding_cycles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    university_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("universities.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
