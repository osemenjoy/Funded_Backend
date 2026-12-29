import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditLog
from app.modules.auth.models import User

_SENSITIVE_FIELD_FRAGMENTS = ("password", "token", "secret")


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
            sanitized[field] = change

    entry = AdminAuditLog(
        admin_user_id=admin_user.id if admin_user is not None else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        changes=sanitized or None,
    )
    db.add(entry)
    return entry
