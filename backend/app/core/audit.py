"""Centralized, redacted audit-event creation for the application."""

import json
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.auth.models import AuditLog


_SENSITIVE_FIELD = re.compile(r"(?i)(password|token|secret|authorization|cookie)")
_SENSITIVE_TEXT = re.compile(r"(?i)(password|token|secret|authorization|cookie)(\s*[=:]\s*)([^,;\s}]+)")
MAX_DETAILS_LENGTH = 4000
AUDIT_CATEGORY_PREFIXES: dict[str, tuple[str, ...]] = {
    "AUTHENTICATION": ("AUTH_", "SESSION_"),
    "ADMINISTRATION": ("USER_", "REGISTRATION_"),
    "RUNTIME": ("RUNTIME_",),
    "WORKSPACE": ("WORKSPACE_",),
    "DEVELOPER": ("DEVELOPER_",),
    "PARENTAL": ("PARENT_",),
    "PROJECT": ("PROJECT_",),
    "STORAGE": ("FILE_",),
    "MESSAGING": ("MESSAGE_", "CHAT_"),
    "SOCIAL": ("FRIEND_", "BLOCK_"),
    "SECURITY": ("SECURITY_",),
}


def _redact(value: Any, key: str | None = None) -> Any:
    if key and _SENSITIVE_FIELD.search(key):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {str(item_key): _redact(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, tuple):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", value)
    return value


def serialize_audit_details(details: Mapping[str, Any] | str | None) -> str:
    if details is None:
        return "{}"
    if isinstance(details, str):
        redacted = _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", details)
    else:
        redacted = json.dumps(_redact(details), ensure_ascii=False, default=str)
    return redacted[:MAX_DETAILS_LENGTH]


def add_audit_log(
    db: Session,
    *,
    actor_id: int | None,
    action: str,
    target_type: str,
    target_id: str | int | None = None,
    details: Mapping[str, Any] | str | None = None,
) -> AuditLog:
    event = AuditLog(
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        details=serialize_audit_details(details),
    )
    db.add(event)
    return event


def audit_category(action: str) -> str:
    for category, prefixes in AUDIT_CATEGORY_PREFIXES.items():
        if any(action.startswith(prefix) for prefix in prefixes):
            return category
    return "OTHER"


def serialize_audit_event(row: AuditLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "actor_id": row.actor_id,
        "action": row.action,
        "category": audit_category(row.action),
        "target_type": row.target_type,
        "target_id": row.target_id,
        "details": serialize_audit_details(row.details),
        "created_at": row.created_at,
    }


def list_audit_events(
    db: Session,
    *,
    limit: int = 100,
    before_id: int | None = None,
    action: str | None = None,
    category: str | None = None,
    target_type: str | None = None,
    actor_id: int | None = None,
) -> list[dict[str, Any]]:
    query = select(AuditLog)
    if before_id is not None:
        query = query.where(AuditLog.id < before_id)
    if action:
        query = query.where(AuditLog.action == action)
    if target_type:
        query = query.where(AuditLog.target_type == target_type)
    if actor_id is not None:
        query = query.where(AuditLog.actor_id == actor_id)
    if category:
        prefixes = AUDIT_CATEGORY_PREFIXES.get(category.upper())
        if not prefixes:
            return []
        query = query.where(or_(*(AuditLog.action.like(f"{prefix}%") for prefix in prefixes)))
    rows = db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)).all()
    return [serialize_audit_event(row) for row in rows]
