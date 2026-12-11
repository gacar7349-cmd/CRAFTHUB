from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import admin_user
from backend.app.auth.models import Role, User
from backend.app.core.database import get_db
from backend.app.core.audit import list_audit_events
from backend.app.admin.service import (
    change_role as change_role_service,
    change_status as change_status_service,
    delete_user as delete_user_service,
    list_user_sessions as list_user_sessions_service,
    list_users as list_users_service,
    revoke_user_session as revoke_user_session_service,
)
from backend.app.workspaces.runtime_service import list_runtime_workers, set_worker_revocation

router = APIRouter(prefix="/api/v1/admin", tags=["admin-users"])

class RoleUpdate(BaseModel):
    role: Role

class ActiveUpdate(BaseModel):
    is_active: bool

@router.get("/users")
def list_users(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return list_users_service(db)


@router.get("/users/{user_id}/sessions")
def list_user_sessions(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return list_user_sessions_service(db, admin=admin, user_id=user_id)


@router.delete("/users/{user_id}/sessions/{session_id}", status_code=204)
def revoke_user_session(user_id: int, session_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    revoke_user_session_service(db, admin=admin, user_id=user_id, session_id=session_id)

@router.patch("/users/{user_id}/role")
def change_role(user_id: int, payload: RoleUpdate, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return change_role_service(db, admin=admin, user_id=user_id, role=payload.role)

@router.patch("/users/{user_id}/status")
def change_status(user_id: int, payload: ActiveUpdate, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return change_status_service(db, admin=admin, user_id=user_id, is_active=payload.is_active)

@router.delete("/users/{user_id}")
def delete_user(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return delete_user_service(db, admin=admin, user_id=user_id)

@router.get("/audit-logs")
def audit_logs(
    _: User = Depends(admin_user),
    db: Session = Depends(get_db),
    action: str | None = Query(default=None),
    category: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    actor_id: int | None = Query(default=None, ge=1),
    before_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
):
    return list_audit_events(db, limit=limit, before_id=before_id, action=action, category=category, target_type=target_type, actor_id=actor_id)


@router.get("/runtime-workers")
def runtime_workers(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return list_runtime_workers(db)


@router.post("/runtime-workers/{worker_id}/revoke")
def revoke_runtime_worker(worker_id: str, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return set_worker_revocation(worker_id, revoked=True, actor_id=admin.id, db=db)


@router.post("/runtime-workers/{worker_id}/restore")
def restore_runtime_worker(worker_id: str, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    return set_worker_revocation(worker_id, revoked=False, actor_id=admin.id, db=db)
