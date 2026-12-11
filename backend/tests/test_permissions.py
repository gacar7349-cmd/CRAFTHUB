from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from backend.app.auth.models import Role, User
from backend.app.auth.permissions import ensure_permission, has_permission
from backend.app.developer.center_models import UserPermissionGrant


class _Scalars:
    def __init__(self, values: list[UserPermissionGrant]) -> None:
        self.values = values

    def all(self) -> list[UserPermissionGrant]:
        return self.values


class _PermissionDb:
    def __init__(self, *grants: UserPermissionGrant) -> None:
        self.grants = list(grants)

    def scalars(self, _query: object) -> _Scalars:
        return _Scalars(self.grants)


def _user(user_id: int, role: str = Role.MEMBER.value, *, is_active: bool = True) -> User:
    return User(
        id=user_id,
        username=f"permission-{user_id}",
        email=f"permission-{user_id}@example.com",
        password_hash="hash",
        role=role,
        is_active=is_active,
    )


def test_owner_and_role_defaults_are_centralized() -> None:
    db = _PermissionDb()
    assert has_permission(db, _user(1, Role.OWNER.value), "ANY_PERMISSION")
    assert has_permission(db, _user(2, Role.ADMIN.value), "CAN_ASSIGN_DEVELOPER_TASKS")
    assert not has_permission(db, _user(3), "CAN_ASSIGN_DEVELOPER_TASKS")


def test_grants_respect_project_scope_and_expiry_even_with_naive_db_timestamp() -> None:
    grant = UserPermissionGrant(
        user_id=4,
        permission_code="CAN_ASSIGN_DEVELOPER_TASKS",
        project_id=9,
        expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5),
    )
    db = _PermissionDb(grant)
    user = _user(4)

    assert has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id=9)
    assert not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id=10)

    grant.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    assert not has_permission(db, user, "CAN_ASSIGN_DEVELOPER_TASKS", project_id=9)


def test_inactive_users_cannot_use_permission_grants() -> None:
    grant = UserPermissionGrant(user_id=5, permission_code="CAN_ASSIGN_DEVELOPER_TASKS")
    assert not has_permission(_PermissionDb(grant), _user(5, is_active=False), "CAN_ASSIGN_DEVELOPER_TASKS")


def test_ensure_permission_uses_standard_forbidden_error() -> None:
    with pytest.raises(HTTPException) as error:
        ensure_permission(_PermissionDb(), _user(6), "CAN_ASSIGN_DEVELOPER_TASKS")

    assert error.value.status_code == 403
    assert error.value.detail == "Berechtigung fehlt: CAN_ASSIGN_DEVELOPER_TASKS"
