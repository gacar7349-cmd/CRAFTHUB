from backend.app.auth.models import Role, User
from backend.app.auth.role_policy import evaluate_role_change, evaluate_status_change, evaluate_user_deletion


def _user(user_id: int, role: str, *, is_active: bool = True) -> User:
    return User(id=user_id, username=f"policy-{user_id}", email=f"policy-{user_id}@example.com", password_hash="hash", role=role, is_active=is_active)


def test_non_owner_cannot_manage_admin_roles() -> None:
    decision = evaluate_role_change(_user(1, Role.ADMIN.value), _user(2, Role.MEMBER.value), Role.ADMIN, owner_count=1)

    assert not decision.allowed
    assert decision.denial_code == "ADMIN_ROLE_RESTRICTED"


def test_last_owner_cannot_be_demoted() -> None:
    decision = evaluate_role_change(_user(1, Role.OWNER.value), _user(2, Role.OWNER.value), Role.ADMIN, owner_count=1)

    assert not decision.allowed
    assert decision.denial_code == "LAST_OWNER"


def test_last_active_owner_cannot_be_deactivated() -> None:
    decision = evaluate_status_change(_user(1, Role.OWNER.value), _user(2, Role.OWNER.value), False, active_owner_count=1)

    assert not decision.allowed
    assert decision.denial_code == "LAST_ACTIVE_OWNER"


def test_admin_can_delete_inactive_member_but_not_another_admin() -> None:
    admin = _user(1, Role.ADMIN.value)

    assert evaluate_user_deletion(admin, _user(2, Role.MEMBER.value, is_active=False)).allowed
    decision = evaluate_user_deletion(admin, _user(3, Role.ADMIN.value, is_active=False))
    assert not decision.allowed
    assert decision.denial_code == "ADMIN_DELETION_RESTRICTED"
