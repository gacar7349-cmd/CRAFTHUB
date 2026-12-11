"""Central role-management decisions for platform administration."""

from dataclasses import dataclass

from backend.app.auth.models import Role, User


PLATFORM_ADMIN_ROLES = frozenset({Role.OWNER.value, Role.ADMIN.value})


def _role_value(subject: User | Role | str) -> str:
    if isinstance(subject, User):
        return subject.role
    return subject.value if isinstance(subject, Role) else subject


def is_owner(subject: User | Role | str) -> bool:
    return _role_value(subject) == Role.OWNER.value


def is_platform_admin(subject: User | Role | str) -> bool:
    return _role_value(subject) in PLATFORM_ADMIN_ROLES


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    denial_code: str | None = None


def evaluate_role_change(
    actor: User,
    target: User,
    requested_role: Role,
    *,
    owner_count: int,
) -> PolicyDecision:
    if target.id == actor.id and requested_role != Role.OWNER:
        return PolicyDecision(False, "SELF_OWNER_ROLE")
    if not is_owner(actor) and (target.role in PLATFORM_ADMIN_ROLES or requested_role in {Role.OWNER, Role.ADMIN}):
        return PolicyDecision(False, "ADMIN_ROLE_RESTRICTED")
    if requested_role == Role.OWNER and target.role != Role.OWNER.value:
        return PolicyDecision(False, "SINGLE_OWNER")
    if target.role == Role.OWNER.value and requested_role != Role.OWNER and owner_count <= 1:
        return PolicyDecision(False, "LAST_OWNER")
    return PolicyDecision(True)


def evaluate_status_change(
    actor: User,
    target: User,
    is_active: bool,
    *,
    active_owner_count: int,
) -> PolicyDecision:
    if target.id == actor.id and not is_active:
        return PolicyDecision(False, "SELF_DEACTIVATION")
    if not is_owner(actor) and target.role in PLATFORM_ADMIN_ROLES:
        return PolicyDecision(False, "ADMIN_STATUS_RESTRICTED")
    if target.role == Role.OWNER.value and target.is_active and not is_active and active_owner_count <= 1:
        return PolicyDecision(False, "LAST_ACTIVE_OWNER")
    return PolicyDecision(True)


def evaluate_user_deletion(actor: User, target: User) -> PolicyDecision:
    if target.id == actor.id:
        return PolicyDecision(False, "SELF_DELETION")
    if target.role == Role.OWNER.value and target.is_active:
        return PolicyDecision(False, "ACTIVE_OWNER_DELETION")
    if not is_owner(actor) and target.role == Role.ADMIN.value:
        return PolicyDecision(False, "ADMIN_DELETION_RESTRICTED")
    return PolicyDecision(True)
