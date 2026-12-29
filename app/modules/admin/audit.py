import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User

_SENSITIVE_FIELD_FRAGMENTS = ("password", "token", "secret")


def json_safe(value: Any) -> Any:
    """Convert values to JSON-serialisable primitives for the JSONB audit column."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (uuid.UUID, datetime, date)):
        return str(value.isoformat()) if isinstance(value, (datetime, date)) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    return value


def record_audit(
    db: Session,
    admin_user: User | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    changes: dict[str, Any] | None,
) -> AdminAuditLog:
    """Stage an audit row in the caller's transaction (caller commits/rolls back).

    `changes` should contain only changed fields as {field: {"from": x, "to": y}}.
    Password/token-like fields are never stored.
    """
    sanitized: dict[str, Any] = {}
    if changes:
        for field, change in changes.items():
            if any(fragment in field.lower() for fragment in _SENSITIVE_FIELD_FRAGMENTS):
                continue
            sanitized[field] = json_safe(change)

    entry = AdminAuditLog(
        admin_user_id=admin_user.id if admin_user is not None else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        changes=sanitized or None,
    )
    db.add(entry)
    return entry


def snapshot_changes(entity: Any, updates: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Apply `updates` to `entity`, returning only fields that actually changed."""
    changes: dict[str, dict[str, Any]] = {}
    for field, new_value in updates.items():
        old_value = getattr(entity, field)
        if old_value != new_value:
            changes[field] = {"from": json_safe(old_value), "to": json_safe(new_value)}
            setattr(entity, field, new_value)
    return changes


def create_changes(values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build an audit changes map for a create action."""
    return {
        field: {"from": None, "to": json_safe(value)}
        for field, value in values.items()
        if value is not None
    }
