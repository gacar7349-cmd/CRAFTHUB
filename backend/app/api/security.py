from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import AuditLog, RegistrationRequest, User
from backend.app.auth.role_policy import is_platform_admin
from backend.app.core.config import get_settings
from backend.app.core.audit import list_audit_events
from backend.app.core.database import get_db
from backend.app.developer.center_models import PermissionDefinition, SkillRequest, SkillRequestStatus, TaskApproval, TaskApprovalStatus
from backend.app.notifications.models import Notification

router = APIRouter(prefix="/api/v1/security", tags=["security"])


def require_admin(user: User) -> User:
    if not is_platform_admin(user):
        raise HTTPException(status_code=403, detail="Owner- oder Administratorrechte erforderlich.")
    return user


@router.get("/overview")
def security_overview(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    require_admin(user)
    users = db.scalars(select(User)).all()
    role_counts = Counter(item.role for item in users)
    return {
        "users": {"total": len(users), "active": sum(item.is_active for item in users), "inactive": sum(not item.is_active for item in users), "unverified": sum(not item.email_verified for item in users)},
        "roles": dict(role_counts),
        "pending_registrations": db.scalar(select(func.count(RegistrationRequest.id)).where(RegistrationRequest.status == "PENDING")) or 0,
        "pending_skill_requests": db.scalar(select(func.count(SkillRequest.id)).where(SkillRequest.status == SkillRequestStatus.PENDING.value)) or 0,
        "pending_task_approvals": db.scalar(select(func.count(TaskApproval.id)).where(TaskApproval.status == TaskApprovalStatus.PENDING.value)) or 0,
        "unread_notifications": db.scalar(select(func.count(Notification.id)).where(Notification.read_at.is_(None))) or 0,
        "audit_events": db.scalar(select(func.count(AuditLog.id))) or 0,
    }


@router.get("/checks")
def security_checks(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    require_admin(user)
    settings = get_settings()
    secret_is_safe = len(settings.secret_key) >= 32 and settings.secret_key not in {"replace-with-a-long-random-production-secret", "local-development-only-change-me"}
    origins_are_explicit = bool(settings.cors_origins) and "*" not in settings.cors_origins
    database_dialect = settings.database_url.split(":", 1)[0].split("+", 1)[0]
    checks = [
        {"key": "secret_key", "label": "SECRET_KEY ist nicht der Entwicklungsplatzhalter", "ok": secret_is_safe, "severity": "HIGH" if not secret_is_safe else "INFO"},
        {"key": "cors", "label": "CORS erlaubt keine Wildcard-Origin", "ok": origins_are_explicit, "severity": "HIGH" if not origins_are_explicit else "INFO"},
        {"key": "database", "label": "Produktionsdatenbank ist kein SQLite-Fallback", "ok": settings.environment != "production" or database_dialect != "sqlite", "severity": "HIGH" if settings.environment == "production" and database_dialect == "sqlite" else "INFO"},
        {"key": "environment", "label": "Laufzeitumgebung", "ok": settings.environment != "production" or secret_is_safe, "severity": "INFO" if settings.environment != "production" else "HIGH"},
    ]
    return {"environment": settings.environment, "database": database_dialect, "checks": checks, "failed": sum(not item["ok"] for item in checks)}


@router.get("/audit")
def security_audit(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    action: str | None = Query(default=None),
    category: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    actor_id: int | None = Query(default=None, ge=1),
    before_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    require_admin(user)
    return list_audit_events(db, limit=limit, before_id=before_id, action=action, category=category, target_type=target_type, actor_id=actor_id)


@router.get("/permissions")
def security_permissions(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    require_admin(user)
    return [{"code": item.code, "name": item.name, "description": item.description} for item in db.scalars(select(PermissionDefinition).order_by(PermissionDefinition.code.asc())).all()]
