from datetime import datetime, timezone

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import Role, User
from backend.app.auth.role_policy import is_owner
from backend.app.core.database import get_db
from backend.app.developer.center_models import UserPermissionGrant


ROLE_DEFAULT_PERMISSIONS: dict[str, set[str]] = {
    Role.ADMIN.value: {
        "CAN_APPROVE_DEVELOPER_SKILLS",
        "CAN_APPROVE_DEVELOPER_TASKS",
        "CAN_ASSIGN_DEVELOPER_TASKS",
        "CAN_VIEW_DEVELOPER_AUDIT",
    },
    Role.DEVELOPER.value: {"CAN_CREATE_DEVELOPER_TASKS"},
}


def _utc(value: datetime) -> datetime:
    """Treat database timestamps without tzinfo as UTC for safe comparisons."""

    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def has_permission(db: Session, user: User, code: str, project_id: int | None = None) -> bool:
    if not user.is_active:
        return False
    if is_owner(user):
        return True
    if code in ROLE_DEFAULT_PERMISSIONS.get(user.role, set()):
        return True
    now = datetime.now(timezone.utc)
    query = select(UserPermissionGrant).where(
        UserPermissionGrant.user_id == user.id,
        UserPermissionGrant.permission_code == code,
        UserPermissionGrant.revoked_at.is_(None),
    )
    grants = db.scalars(query).all()
    return any(
        grant.project_id in {None, project_id}
        and (grant.expires_at is None or _utc(grant.expires_at) > now)
        for grant in grants
    )


def ensure_permission(db: Session, user: User, code: str, project_id: int | None = None) -> None:
    """Raise the standard API error when a permission is missing."""

    if not has_permission(db, user, code, project_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Berechtigung fehlt: {code}")


def require_permission(code: str):
    def dependency(user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        ensure_permission(db, user, code)
        return user

    return dependency
