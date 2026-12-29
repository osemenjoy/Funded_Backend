import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.time import utcnow
from app.modules.admin.audit import record_audit
from app.modules.auth.models import User
from app.modules.funding.models import FundingCycle, FundingOpportunity
from app.modules.professors.models import Professor
from app.modules.verification.models import (
    VerificationHistory,
    VerificationMethod,
    VerificationTargetType,
)

_TARGET_CONFIG: dict[VerificationTargetType, tuple[Any, str, str]] = {
    VerificationTargetType.FUNDING_OPPORTUNITY: (
        FundingOpportunity,
        "funding_opportunity_id",
        "Funding opportunity",
    ),
    VerificationTargetType.FUNDING_CYCLE: (
        FundingCycle,
        "funding_cycle_id",
        "Funding cycle",
    ),
    VerificationTargetType.PROFESSOR: (Professor, "professor_id", "Professor"),
}


@dataclass(frozen=True)
class VerificationInconsistency:
    target_type: VerificationTargetType
    target_id: uuid.UUID
    display_name: str
    actual_status: VerificationStatus
    expected_status: VerificationStatus
    actual_verified_at: datetime | None
    expected_verified_at: datetime | None


@dataclass(frozen=True)
class QueueEntry:
    target_type: VerificationTargetType
    id: uuid.UUID
    display_name: str
    verification_status: VerificationStatus
    verified_at: datetime | None
    age_days: int


def _to_target_type(target_type: VerificationTargetType | str) -> VerificationTargetType:
    try:
        return VerificationTargetType(target_type)
    except ValueError as exc:
        raise ValidationError(f"Unknown target_type: {target_type}") from exc


def _to_status(status: VerificationStatus | str) -> VerificationStatus:
    try:
        return VerificationStatus(status)
    except ValueError as exc:
        raise ValidationError(f"Unknown verification status: {status}") from exc


def _to_method(method: VerificationMethod | str) -> VerificationMethod:
    try:
        return VerificationMethod(method)
    except ValueError as exc:
        raise ValidationError(f"Unknown verification method: {method}") from exc


def _target_column(target_type: VerificationTargetType) -> str:
    return _TARGET_CONFIG[target_type][1]


def _display_name(target_type: VerificationTargetType, target: Any) -> str:
    if target_type is VerificationTargetType.FUNDING_OPPORTUNITY:
        return str(target.title)
    if target_type is VerificationTargetType.FUNDING_CYCLE:
        return str(target.cycle_name or f"Cycle {target.id}")
    return str(target.full_name)


def _is_valid_http_url(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def get_target(db: Session, target_type: VerificationTargetType | str, target_id: uuid.UUID) -> Any:
    target_enum = _to_target_type(target_type)
    model, _, label = _TARGET_CONFIG[target_enum]
    target = db.get(model, target_id)
    if target is None:
        raise NotFoundError(f"{label} not found")
    return target


def _validate_rules(
    *,
    target_type: VerificationTargetType,
    target: Any,
    status: VerificationStatus,
    method: VerificationMethod,
    evidence_url: str | None,
    notes: str | None,
) -> tuple[str | None, str | None]:
    if method is VerificationMethod.MANUAL and status is VerificationStatus.STALE:
        raise ValidationError(
            "Verification status 'stale' can only be set by automated verification",
            code="stale_manual_forbidden",
        )

    cleaned_evidence = evidence_url.strip() if evidence_url is not None else None
    cleaned_notes = notes.strip() if notes is not None else None

    if status is VerificationStatus.VERIFIED:
        if not cleaned_evidence:
            raise ValidationError(
                "evidence_url is required when status is verified",
                code="evidence_url_required",
            )
        if not _is_valid_http_url(cleaned_evidence):
            raise ValidationError(
                "evidence_url must be a valid http or https URL",
                code="invalid_evidence_url",
            )
    if (
        status in {VerificationStatus.REJECTED, VerificationStatus.NEEDS_RECHECK}
        and not cleaned_notes
    ):
        raise ValidationError(
            "notes is required when status is rejected or needs_recheck",
            code="notes_required",
        )

    if (
        status is VerificationStatus.VERIFIED
        and target_type
        in {VerificationTargetType.FUNDING_OPPORTUNITY, VerificationTargetType.FUNDING_CYCLE}
        and not getattr(target, "source_url", None)
    ):
        raise ConflictError(
            "Cannot verify: missing required field(s): source_url",
            code="verification_blocked",
            details={"missing_fields": ["source_url"]},
        )
    return cleaned_evidence or None, cleaned_notes or None


def record_verification(
    db: Session,
    admin_user: User | None,
    target_type: VerificationTargetType | str,
    target_id: uuid.UUID,
    status: VerificationStatus | str,
    method: VerificationMethod | str,
    evidence_url: str | None = None,
    notes: str | None = None,
) -> VerificationHistory:
    """Record a verification event and update the record's cached state atomically."""
    target_enum = _to_target_type(target_type)
    status_enum = _to_status(status)
    method_enum = _to_method(method)
    if method_enum is VerificationMethod.MANUAL and admin_user is None:
        raise ValidationError("Manual verification requires an admin user", code="admin_required")

    model, history_column, label = _TARGET_CONFIG[target_enum]
    # Lock the target row so concurrent verifications serialize and the cached
    # columns always match the last history event.
    target = db.scalar(select(model).where(model.id == target_id).with_for_update())
    if target is None:
        raise NotFoundError(f"{label} not found")

    cleaned_evidence, cleaned_notes = _validate_rules(
        target_type=target_enum,
        target=target,
        status=status_enum,
        method=method_enum,
        evidence_url=evidence_url,
        notes=notes,
    )

    verified_by = (
        admin_user.id
        if method_enum is VerificationMethod.MANUAL and admin_user is not None
        else None
    )
    now = utcnow()

    try:
        history = VerificationHistory(
            verification_status=status_enum,
            verification_method=method_enum,
            evidence_url=cleaned_evidence,
            notes=cleaned_notes,
            verified_by=verified_by,
            verified_at=now,
            **{history_column: target_id},
        )
        db.add(history)

        changes: dict[str, dict[str, Any]] = {}
        old_status = target.verification_status
        if old_status != status_enum:
            changes["verification_status"] = {
                "from": old_status.value if old_status is not None else None,
                "to": status_enum.value,
            }
        target.verification_status = status_enum
        if status_enum is VerificationStatus.VERIFIED:
            old_verified_at = target.verified_at
            target.verified_at = now
            changes["verified_at"] = {
                "from": old_verified_at.isoformat() if old_verified_at is not None else None,
                "to": now.isoformat(),
            }

        record_audit(
            db,
            admin_user,
            "verify",
            target_enum.value,
            target_id,
            changes or None,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(history)
    return history
