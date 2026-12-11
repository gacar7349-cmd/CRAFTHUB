from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import admin_user
from backend.app.auth.models import AuditLog, ParentAccessGrant, ParentAccount, ParentSession, RegistrationRequest, Role, User, UserSession
from backend.app.auth.security import fixed_session_expiry, revoke_user_sessions
from backend.app.api.files import remove_storage_file
from backend.app.db import get_db
from backend.app.core.config import get_settings
from backend.app.core.audit import add_audit_log
from backend.app.developer.models import BugComment, BugHistory, BugReport
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, Conversation, ConversationMember, Message, MessageReaction, PinnedMessage
from backend.app.projects.models import Project, ProjectFile, ProjectInvitation, ProjectMember
from backend.app.social.models import Block, FriendRequest, Friendship
from backend.app.developer.center_models import DeveloperProfile, DeveloperSkill, DeveloperTask, SkillRequest, TaskApproval, TaskAssignment, TaskComment, TaskHistory, UserPermissionGrant, Workspace, WorkspaceAccessGrant

router = APIRouter(prefix="/api/v1/admin", tags=["admin-users"])

class RoleUpdate(BaseModel):
    role: Role

class ActiveUpdate(BaseModel):
    is_active: bool

def audit(db: Session, actor: User, action: str, target: User, details: dict) -> None:
    add_audit_log(db, actor_id=actor.id, action=action, target_type="USER", target_id=target.id, details=details)

def as_user(user: User, db: Session) -> dict:
    parent_account = None
    grant = db.scalar(select(ParentAccessGrant).where(ParentAccessGrant.child_user_id == user.id).order_by(ParentAccessGrant.created_at.desc()))
    if grant:
        account = db.get(ParentAccount, grant.parent_account_id) if grant.parent_account_id else None
        parent_account = {
            "id": account.id if account else None,
            "email": account.email if account else grant.parent_email,
            "status": "ACTIVE" if account and account.password_hash else "INVITED",
            "is_active": account.is_active if account else True,
            "password_set": bool(account and account.password_hash),
            "created_at": account.created_at if account else grant.created_at,
            "last_login_at": account.last_login_at if account else None,
        }
    return {"id": user.id, "username": user.username, "email": user.email, "role": user.role, "is_active": user.is_active, "email_verified": user.email_verified, "age_group": user.age_group, "parental_consent_verified": user.parental_consent_verified, "created_at": user.created_at, "parent_account": parent_account}


def ensure_session_management_allowed(admin: User, target: User) -> None:
    if admin.role != Role.OWNER.value and target.role in {Role.OWNER.value, Role.ADMIN.value}:
        raise HTTPException(403, "Nur der Owner darf Owner- oder Admin-Sessions verwalten.")

@router.get("/users")
def list_users(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    return [as_user(user, db) for user in db.scalars(select(User).order_by(User.created_at.desc())).all()]


@router.get("/users/{user_id}/sessions")
def list_user_sessions(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    ensure_session_management_allowed(admin, target)
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(UserSession).where(UserSession.user_id == target.id, UserSession.revoked_at.is_(None)).order_by(UserSession.last_seen_at.desc())).all()
    active = []
    for row in rows:
        effective_expiry = fixed_session_expiry(row.created_at, row.expires_at)
        if effective_expiry <= now:
            row.revoked_at = now
            continue
        if row.expires_at.tzinfo is None or effective_expiry < row.expires_at:
            row.expires_at = effective_expiry
        active.append((row, effective_expiry))
    db.commit()
    return [{"id": row.id, "user_id": target.id, "username": target.username, "ip_address": row.ip_address, "user_agent": row.user_agent, "created_at": row.created_at, "last_seen_at": row.last_seen_at, "expires_at": effective_expiry} for row, effective_expiry in active]


@router.delete("/users/{user_id}/sessions/{session_id}", status_code=204)
def revoke_user_session(user_id: int, session_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    ensure_session_management_allowed(admin, target)
    session = db.get(UserSession, session_id)
    if not session or session.user_id != target.id or session.revoked_at is not None:
        raise HTTPException(404, "Session nicht gefunden.")
    session.revoked_at = datetime.now(timezone.utc)
    audit(db, admin, "USER_SESSION_REVOKED", target, {"session_id": session_id})
    db.commit()

@router.patch("/users/{user_id}/role")
def change_role(user_id: int, payload: RoleUpdate, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target: raise HTTPException(404, "Benutzer nicht gefunden.")
    if target.id == admin.id and payload.role != Role.OWNER: raise HTTPException(409, "Du kannst deine eigene Owner-Rolle nicht entfernen.")
    if admin.role != Role.OWNER.value and (target.role in {Role.OWNER.value, Role.ADMIN.value} or payload.role in {Role.OWNER, Role.ADMIN}): raise HTTPException(403, "Nur der Owner darf Owner- oder Admin-Rollen verwalten.")
    if payload.role == Role.OWNER and target.role != Role.OWNER.value:
        raise HTTPException(409, "CraftHub hat genau einen Owner. Verwende stattdessen die Admin-Rolle.")
    if target.role == Role.OWNER.value and payload.role != Role.OWNER:
        owner_count = db.scalar(select(func.count(User.id)).where(User.role == Role.OWNER.value)) or 0
        if owner_count <= 1: raise HTTPException(409, "Der letzte Owner darf nicht entfernt werden.")
    previous = target.role; target.role = payload.role.value
    revoked_sessions = revoke_user_sessions(db, target.id)
    audit(db, admin, "USER_ROLE_CHANGED", target, {"from": previous, "to": target.role, "revoked_sessions": revoked_sessions}); db.commit()
    return as_user(target, db)

@router.patch("/users/{user_id}/status")
def change_status(user_id: int, payload: ActiveUpdate, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target: raise HTTPException(404, "Benutzer nicht gefunden.")
    if target.id == admin.id and not payload.is_active: raise HTTPException(409, "Du kannst deinen eigenen Account nicht deaktivieren.")
    if admin.role != Role.OWNER.value and target.role in {Role.OWNER.value, Role.ADMIN.value}: raise HTTPException(403, "Nur der Owner darf Administratoren sperren.")
    if target.role == Role.OWNER.value and target.is_active and not payload.is_active:
        active_owners = db.scalar(select(func.count(User.id)).where(User.role == Role.OWNER.value, User.is_active.is_(True))) or 0
        if active_owners <= 1:
            raise HTTPException(409, "Der letzte aktive Owner darf nicht deaktiviert werden.")
    target.is_active = payload.is_active
    revoked_sessions = revoke_user_sessions(db, target.id) if not target.is_active else 0
    audit(db, admin, "USER_STATUS_CHANGED", target, {"is_active": target.is_active, "revoked_sessions": revoked_sessions}); db.commit()
    return as_user(target, db)

@router.delete("/users/{user_id}")
def delete_user(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    if target.id == admin.id:
        raise HTTPException(409, "Du kannst deinen eigenen Account nicht löschen.")
    if target.role == Role.OWNER.value and target.is_active:
        raise HTTPException(409, "Aktive Owner-Accounts können nicht gelöscht werden.")
    if admin.role != Role.OWNER.value and target.role == Role.ADMIN.value:
        raise HTTPException(403, "Nur der Owner darf Admin-Accounts löschen.")

    # Audit-Eintrag bleibt erhalten, aber ohne Fremdschlüssel auf den gelöschten Nutzer.
    audit(db, admin, "USER_DELETED", target, {"deletion": "permanent"})
    db.flush()
    db.execute(delete(UserSession).where(UserSession.user_id == target.id))
    db.execute(delete(ParentSession).where(ParentSession.grant_id.in_(select(ParentAccessGrant.id).where(ParentAccessGrant.child_user_id == target.id))))
    db.execute(delete(ParentAccessGrant).where(ParentAccessGrant.child_user_id == target.id))

    project_ids = [row[0] for row in db.execute(select(Project.id).where(Project.owner_id == target.id)).all()]
    bug_ids = [row[0] for row in db.execute(select(BugReport.id).where((BugReport.reporter_id == target.id) | BugReport.project_id.in_(project_ids or [-1]))).all()]
    conversation_ids = [row[0] for row in db.execute(select(Conversation.id).where(Conversation.created_by == target.id)).all()]
    message_ids = [row[0] for row in db.execute(select(Message.id).where(Message.sender_id == target.id)).all()]

    if message_ids:
        db.execute(delete(MessageReaction).where(MessageReaction.message_id.in_(message_ids)))
        db.execute(delete(PinnedMessage).where(PinnedMessage.message_id.in_(message_ids)))
        db.execute(delete(Message).where(Message.id.in_(message_ids)))
    if conversation_ids:
        db.execute(delete(MessageReaction).where(MessageReaction.message_id.in_(select(Message.id).where(Message.conversation_id.in_(conversation_ids)))))
        db.execute(delete(PinnedMessage).where(PinnedMessage.message_id.in_(select(Message.id).where(Message.conversation_id.in_(conversation_ids)))))
        db.execute(delete(Message).where(Message.conversation_id.in_(conversation_ids)))
        db.execute(delete(ConversationMember).where(ConversationMember.conversation_id.in_(conversation_ids)))
        db.execute(delete(Conversation).where(Conversation.id.in_(conversation_ids)))
    db.execute(delete(ConversationMember).where(ConversationMember.user_id == target.id))
    db.execute(delete(ChatRequest).where((ChatRequest.sender_id == target.id) | (ChatRequest.receiver_id == target.id)))
    db.execute(delete(MessageReaction).where(MessageReaction.user_id == target.id))
    db.execute(delete(PinnedMessage).where(PinnedMessage.pinned_by == target.id))

    db.execute(delete(FriendRequest).where((FriendRequest.sender_id == target.id) | (FriendRequest.receiver_id == target.id)))
    db.execute(delete(Friendship).where((Friendship.user_id == target.id) | (Friendship.friend_id == target.id)))
    db.execute(delete(Block).where((Block.blocker_id == target.id) | (Block.blocked_id == target.id)))

    db.execute(delete(ProjectInvitation).where((ProjectInvitation.inviter_id == target.id) | (ProjectInvitation.invitee_id == target.id)))

    if bug_ids:
        db.execute(delete(BugComment).where(BugComment.bug_id.in_(bug_ids)))
        db.execute(delete(BugHistory).where(BugHistory.bug_id.in_(bug_ids)))
        db.execute(delete(BugReport).where(BugReport.id.in_(bug_ids)))
    db.execute(update(BugReport).where(BugReport.assignee_id == target.id).values(assignee_id=None))
    db.execute(delete(BugComment).where(BugComment.author_id == target.id))
    db.execute(delete(BugHistory).where(BugHistory.actor_id == target.id))

    if project_ids:
        db.execute(delete(ProjectFile).where(ProjectFile.project_id.in_(project_ids)))
        db.execute(delete(ProjectMember).where(ProjectMember.project_id.in_(project_ids)))
        db.execute(update(BugReport).where(BugReport.project_id.in_(project_ids)).values(project_id=None))
        db.execute(delete(Project).where(Project.id.in_(project_ids)))
    db.execute(delete(ProjectFile).where(ProjectFile.added_by == target.id))
    db.execute(delete(ProjectMember).where(ProjectMember.user_id == target.id))

    task_ids = [row[0] for row in db.execute(select(DeveloperTask.id).where(DeveloperTask.creator_id == target.id)).all()]
    if task_ids:
        db.execute(delete(TaskApproval).where(TaskApproval.task_id.in_(task_ids)))
        db.execute(delete(TaskAssignment).where(TaskAssignment.task_id.in_(task_ids)))
        db.execute(delete(TaskComment).where(TaskComment.task_id.in_(task_ids)))
        db.execute(delete(TaskHistory).where(TaskHistory.task_id.in_(task_ids)))
        db.execute(delete(DeveloperTask).where(DeveloperTask.id.in_(task_ids)))
    db.execute(update(DeveloperTask).where(DeveloperTask.assignee_id == target.id).values(assignee_id=None))
    db.execute(delete(TaskAssignment).where((TaskAssignment.user_id == target.id) | (TaskAssignment.assigned_by_id == target.id)))
    db.execute(delete(TaskComment).where(TaskComment.author_id == target.id))
    db.execute(delete(TaskHistory).where(TaskHistory.actor_id == target.id))
    db.execute(delete(TaskApproval).where(TaskApproval.requester_id == target.id))
    db.execute(update(TaskApproval).where(TaskApproval.reviewer_id == target.id).values(reviewer_id=None))
    db.execute(delete(SkillRequest).where(SkillRequest.user_id == target.id))
    db.execute(update(SkillRequest).where(SkillRequest.reviewed_by_id == target.id).values(reviewed_by_id=None))
    db.execute(delete(UserPermissionGrant).where((UserPermissionGrant.user_id == target.id) | (UserPermissionGrant.granted_by_id == target.id)))
    db.execute(delete(DeveloperSkill).where(DeveloperSkill.user_id == target.id))
    db.execute(delete(DeveloperProfile).where(DeveloperProfile.user_id == target.id))
    workspace_ids = [row[0] for row in db.execute(select(Workspace.id).where(Workspace.owner_id == target.id)).all()]
    if workspace_ids:
        db.execute(delete(WorkspaceAccessGrant).where(WorkspaceAccessGrant.workspace_id.in_(workspace_ids)))
        db.execute(delete(Workspace).where(Workspace.id.in_(workspace_ids)))
    db.execute(delete(WorkspaceAccessGrant).where(WorkspaceAccessGrant.user_id == target.id))

    owned_files = db.scalars(select(StoredFile).where(StoredFile.owner_id == target.id)).all()
    db.execute(delete(ProjectFile).where(ProjectFile.file_id.in_(select(StoredFile.id).where(StoredFile.owner_id == target.id))))
    db.execute(delete(StoredFile).where(StoredFile.owner_id == target.id))

    db.execute(update(RegistrationRequest).where(RegistrationRequest.decided_by == target.id).values(decided_by=None))
    db.execute(update(AuditLog).where(AuditLog.actor_id == target.id).values(actor_id=None))
    db.delete(target)
    db.commit()
    for stored_file in owned_files:
        remove_storage_file(stored_file)
    return {"status": "deleted_permanently", "user_id": user_id}

@router.get("/audit-logs")
def audit_logs(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(200)).all()
    return [{"id": row.id, "actor_id": row.actor_id, "action": row.action, "target_type": row.target_type, "target_id": row.target_id, "details": row.details, "created_at": row.created_at} for row in rows]
