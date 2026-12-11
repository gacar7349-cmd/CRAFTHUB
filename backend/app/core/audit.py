"""Centralized, redacted audit-event creation for the application."""

import json
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from backend.app.auth.models import AuditLog


_SENSITIVE_FIELD = re.compile(r"(?i)(password|token|secret|authorization|cookie)")
_SENSITIVE_TEXT = re.compile(r"(?i)(password|token|secret|authorization|cookie)(\s*[=:]\s*)([^,;\s}]+)")
MAX_DETAILS_LENGTH = 4000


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
