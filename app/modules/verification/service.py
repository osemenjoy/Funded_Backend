import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.core.enums import VerificationStatus
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.time import as_utc, utcnow
from app.modules.admin.audit import record_audit
from app.modules.auth.models import User
from app.modules.funding.models import FundingCycle, FundingOpportunity
from app.modules.professors.models import Professor
from app.modules.verification.models import (
    VerificationHistory,
    VerificationMethod,
    VerificationTargetType,
)
from app.modules.verification.schemas import VerificationHistoryRead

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
_QUEUE_STATUSES = {
    VerificationStatus.UNVERIFIED,
    VerificationStatus.NEEDS_RECHECK,
    VerificationStatus.STALE,
}


class InconsistencyCategory(StrEnum):
    UNEXPLAINED_STATE = "unexplained state"
    MISMATCH = "mismatch"


@dataclass(frozen=True)
class VerificationInconsistency:
    target_type: VerificationTargetType
    target_id: uuid.UUID
    display_name: str
    category: InconsistencyCategory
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
        status
        in {
            VerificationStatus.REJECTED,
            VerificationStatus.NEEDS_RECHECK,
            VerificationStatus.UNVERIFIED,
        }
        and not cleaned_notes
    ):
        raise ValidationError(
            "notes is required when status is rejected, needs_recheck, or unverified",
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


def verification_history_to_read(history: VerificationHistory) -> VerificationHistoryRead:
    if history.funding_opportunity_id is not None:
        target_type = VerificationTargetType.FUNDING_OPPORTUNITY
        target_id = history.funding_opportunity_id
    elif history.funding_cycle_id is not None:
        target_type = VerificationTargetType.FUNDING_CYCLE
        target_id = history.funding_cycle_id
    elif history.professor_id is not None:
        target_type = VerificationTargetType.PROFESSOR
        target_id = history.professor_id
    else:  # pragma: no cover - guarded by chk_vh_single_target
        raise ValueError("Verification history row has no target")

    return VerificationHistoryRead(
        id=history.id,
        target_type=target_type,
        target_id=target_id,
        funding_opportunity_id=history.funding_opportunity_id,
        funding_cycle_id=history.funding_cycle_id,
        professor_id=history.professor_id,
        verification_status=history.verification_status,
        verification_method=history.verification_method,
        evidence_url=history.evidence_url,
        notes=history.notes,
        verified_by=history.verified_by,
        verified_at=history.verified_at,
        created_at=history.created_at,
    )


def list_verification_history(
    db: Session,
    *,
    target_type: VerificationTargetType | None,
    target_id: uuid.UUID | None,
    status: VerificationStatus | None,
    verified_by: uuid.UUID | None,
    limit: int,
    offset: int,
) -> tuple[list[VerificationHistory], int]:
    filters: list[ColumnElement[bool]] = []
    if target_type is not None:
        column = getattr(VerificationHistory, _target_column(target_type))
        filters.append(column.is_not(None))
        if target_id is not None:
            filters.append(column == target_id)
    elif target_id is not None:
        filters.append(
            or_(
                VerificationHistory.funding_opportunity_id == target_id,
                VerificationHistory.funding_cycle_id == target_id,
                VerificationHistory.professor_id == target_id,
            )
        )
    if status is not None:
        filters.append(VerificationHistory.verification_status == status)
    if verified_by is not None:
        filters.append(VerificationHistory.verified_by == verified_by)

    total = db.scalar(select(func.count()).select_from(VerificationHistory).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(VerificationHistory)
            .where(*filters)
            .order_by(
                VerificationHistory.verified_at.desc(),
                VerificationHistory.created_at.desc(),
                VerificationHistory.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return rows, total


def reconstruct_state(
    db: Session,
    target_type: VerificationTargetType | str,
    target_id: uuid.UUID,
) -> tuple[VerificationStatus, datetime | None]:
    """Replay verification history in order and return the expected cached state."""
    target_enum = _to_target_type(target_type)
    column = getattr(VerificationHistory, _target_column(target_enum))
    rows = db.scalars(
        select(VerificationHistory)
        .where(column == target_id)
        .order_by(
            VerificationHistory.verified_at.asc(),
            VerificationHistory.created_at.asc(),
            VerificationHistory.id.asc(),
        )
    ).all()

    status = VerificationStatus.UNVERIFIED
    verified_at: datetime | None = None
    for row in rows:
        status = row.verification_status
        if row.verification_status is VerificationStatus.VERIFIED:
            verified_at = row.verified_at
    return status, verified_at


def _same_time(first: datetime | None, second: datetime | None) -> bool:
    if first is None or second is None:
        return first is None and second is None
    return as_utc(first) == as_utc(second)


def find_inconsistencies(db: Session) -> list[VerificationInconsistency]:
    """Find records whose cached state is unexplained or disagrees with history.

    A record with a non-default cached state (status other than ``unverified``
    or a non-null ``verified_at``) and zero history rows is reported as
    ``unexplained state``. Records with history are compared against their
    replayed state and mismatches are reported separately.
    """
    inconsistencies: list[VerificationInconsistency] = []
    for target_type, (model, history_column, _) in _TARGET_CONFIG.items():
        column = getattr(VerificationHistory, history_column)
        history_target_ids = set(
            db.scalars(select(column).where(column.is_not(None)).distinct()).all()
        )
        targets = db.scalars(select(model)).all()
        for target in targets:
            actual_status = target.verification_status
            actual_verified_at = target.verified_at
            has_history = target.id in history_target_ids
            if not has_history:
                if (
                    actual_status is not VerificationStatus.UNVERIFIED
                    or actual_verified_at is not None
                ):
                    inconsistencies.append(
                        VerificationInconsistency(
                            target_type=target_type,
                            target_id=target.id,
                            display_name=_display_name(target_type, target),
                            category=InconsistencyCategory.UNEXPLAINED_STATE,
                            actual_status=actual_status,
                            expected_status=VerificationStatus.UNVERIFIED,
                            actual_verified_at=actual_verified_at,
                            expected_verified_at=None,
                        )
                    )
                continue
            expected_status, expected_verified_at = reconstruct_state(
                db, target_type, target.id
            )
            if actual_status != expected_status or not _same_time(
                actual_verified_at, expected_verified_at
            ):
                inconsistencies.append(
                    VerificationInconsistency(
                        target_type=target_type,
                        target_id=target.id,
                        display_name=_display_name(target_type, target),
                        category=InconsistencyCategory.MISMATCH,
                        actual_status=actual_status,
                        expected_status=expected_status,
                        actual_verified_at=actual_verified_at,
                        expected_verified_at=expected_verified_at,
                    )
                )
    inconsistencies.sort(key=lambda item: (item.target_type.value, str(item.target_id)))
    return inconsistencies


def list_verification_queue(
    db: Session,
    *,
    target_type: VerificationTargetType | None,
    status: VerificationStatus | None,
    limit: int,
    offset: int,
) -> tuple[list[QueueEntry], int]:
    if status is None:
        statuses = list(_QUEUE_STATUSES)
    elif status in _QUEUE_STATUSES:
        statuses = [status]
    else:
        return [], 0

    target_types = list(_TARGET_CONFIG.keys()) if target_type is None else [target_type]
    now = utcnow()
    sortable: list[tuple[datetime, str, QueueEntry]] = []
    for current_type in target_types:
        model, _, _ = _TARGET_CONFIG[current_type]
        rows = db.scalars(select(model).where(model.verification_status.in_(statuses))).all()
        for target in rows:
            reference = as_utc(target.verified_at or target.created_at)
            age_days = max(0, (now - reference).days)
            entry = QueueEntry(
                target_type=current_type,
                id=target.id,
                display_name=_display_name(current_type, target),
                verification_status=target.verification_status,
                verified_at=target.verified_at,
                age_days=age_days,
            )
            sortable.append((reference, str(target.id), entry))

    sortable.sort(key=lambda item: (item[0], item[1]))
    total = len(sortable)
    items = [item[2] for item in sortable[offset : offset + limit]]
    return items, total
