from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import admin_user, current_user
from backend.app.auth.models import AuditLog, RegistrationRequest, RegistrationStatus, User
from backend.app.core.database import get_db

router = APIRouter(prefix="/api/v1", tags=["dashboard"])

@router.get("/dashboard/summary")
def dashboard_summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {
        "user": {"id": user.id, "username": user.username, "email": user.email, "role": user.role},
        "permissions": {
            "admin_panel": user.role in {"OWNER", "ADMIN"},
            "can_manage_projects": user.role in {"OWNER", "ADMIN", "DEVELOPER", "MEMBER"},
        },
        "counts": {
            "users": db.scalar(select(func.count(User.id))) or 0,
            "audit_events": db.scalar(select(func.count(AuditLog.id)).where(AuditLog.actor_id == user.id)) or 0,
        },
    }

@router.get("/admin/overview")
def admin_overview(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    pending = db.scalar(select(func.count(RegistrationRequest.id)).where(RegistrationRequest.status == RegistrationStatus.PENDING)) or 0
    expired = db.scalar(select(func.count(RegistrationRequest.id)).where(RegistrationRequest.status == RegistrationStatus.EXPIRED)) or 0
    return {
        "users": db.scalar(select(func.count(User.id))) or 0,
        "active_users": db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0,
        "pending_registrations": pending,
        "expired_registrations": expired,
        "audit_events": db.scalar(select(func.count(AuditLog.id))) or 0,
    }
