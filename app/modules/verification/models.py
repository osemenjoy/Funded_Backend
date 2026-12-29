import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import conv

from app.core.db import Base, enum_column_type
from app.core.enums import VerificationStatus


class VerificationTargetType(StrEnum):
    FUNDING_OPPORTUNITY = "funding_opportunity"
    FUNDING_CYCLE = "funding_cycle"
    PROFESSOR = "professor"


class VerificationMethod(StrEnum):
    MANUAL = "manual"
    AUTOMATED = "automated"


class VerificationHistory(Base):
    """Append-only record of verification decisions for a target entity."""

    __tablename__ = "verification_history"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(funding_cycle_id, funding_opportunity_id, professor_id) = 1",
            name=conv("chk_vh_single_target"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    funding_cycle_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("funding_cycles.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    funding_opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("funding_opportunities.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    professor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("professors.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_column_type(VerificationStatus, name="verification_status", length=50),
        nullable=False,
        index=True,
    )
    verification_method: Mapped[VerificationMethod] = mapped_column(
        enum_column_type(VerificationMethod, name="verification_method", length=50),
        nullable=False,
    )
    evidence_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
