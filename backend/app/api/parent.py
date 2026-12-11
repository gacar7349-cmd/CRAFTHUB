from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import ParentContext, parent_access
from backend.app.auth.models import ParentAccessGrant, User
from backend.app.auth.schemas import OriginalEmail
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS
from backend.app.auth.parent_service import (
    authenticate_parent,
    approve_chat_request,
    approve_friend_request,
    approve_project_invitation,
    block_child_contact,
    child_profile,
    create_parent_session as create_parent_session_record,
    find_parent_account,
    list_parent_contacts,
    list_parent_conversations,
    list_parent_messages,
    list_parent_project_invitations,
    list_parent_projects,
    parent_attachment,
    require_valid_grant,
    reject_chat_request,
    reject_friend_request,
    reject_project_invitation,
    remove_child_friend,
    revoke_parent_session,
    setup_parent_account,
)
from backend.app.core.database import get_db
from backend.app.core.config import get_settings
from backend.app.core.audit import add_audit_log

router = APIRouter(prefix="/api/v1/parent", tags=["parent-supervision"])


class ParentPasswordSetup(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str = Field(min_length=12, max_length=128)


class ParentLogin(BaseModel):
    email: OriginalEmail
    password: str = Field(min_length=1, max_length=128)


def audit_parent(db: Session, context: ParentContext, action: str, target_id: str | None = None, details: dict | None = None) -> None:
    payload = {"parent_grant_id": context.grant.id, "child_user_id": context.child.id, **(details or {})}
    add_audit_log(db, actor_id=None, action=action, target_type="PARENT_SUPERVISION", target_id=target_id or str(context.child.id), details=payload)


def start_parent_session(request: Request, response: Response, db: Session, grant: ParentAccessGrant, child: User, action: str) -> None:
    raw_session, session = create_parent_session_record(
        db,
        grant=grant,
        ip_address=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent"),
    )
    audit_parent(db, ParentContext(grant=grant, session=session, child=child), action)
    response.set_cookie("crafthub_parent_session", "v1." + raw_session, httponly=True, secure=get_settings().environment == "production", samesite="lax", max_age=SESSION_MAX_AGE_SECONDS, path="/")


@router.get("/access")
def open_parent_access(token: str, request: Request, response: Response, db: Session = Depends(get_db)):
    grant, child = require_valid_grant(db, token=token)
    account = find_parent_account(db, grant.parent_email, active_only=True)
    if account and account.password_hash:
        return {"status": "password_login_required", "email": account.email, "child": child_profile(child)}
    return {"status": "password_setup_required", "email": grant.parent_email, "token": token, "child": child_profile(child)}


@router.post("/setup-password")
def setup_parent_password(payload: ParentPasswordSetup, request: Request, response: Response, db: Session = Depends(get_db)):
    grant, child = setup_parent_account(
        db,
        token=payload.token,
        password=payload.password,
        password_confirmation=payload.password_confirmation,
    )
    start_parent_session(request, response, db, grant, child, "PARENT_PASSWORD_SET")
    db.commit()
    return {"status": "ok", "message": "Elternpasswort eingerichtet.", "child": child_profile(child)}


@router.post("/login")
def parent_login(payload: ParentLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    provided_email = str(payload.email)
    ip_address = request.client.host if request.client else "unknown"
    _, grant, child = authenticate_parent(db, email=provided_email, password=payload.password, ip_address=ip_address)
    start_parent_session(request, response, db, grant, child, "PARENT_LOGIN_SUCCESS")
    db.commit()
    return {"status": "ok", "message": "Elternaufsicht aktiviert.", "child": child_profile(child)}


@router.post("/logout")
def parent_logout(response: Response, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    revoke_parent_session(context.session)
    audit_parent(db, context, "PARENT_SESSION_REVOKED")
    db.commit()
    response.delete_cookie("crafthub_parent_session", path="/")
    return {"status": "ok"}


@router.get("/child")
def parent_child(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    audit_parent(db, context, "PARENT_VIEWED_CHILD_PROFILE")
    db.commit()
    return child_profile(context.child)


@router.get("/friends")
def parent_friends(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    audit_parent(db, context, "PARENT_VIEWED_CONTACTS")
    db.commit()
    return list_parent_contacts(db, child_id=context.child.id)


@router.post("/friend-requests/{request_id}/approve")
def parent_approve_friend_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = approve_friend_request(db, child_id=context.child.id, request_id=request_id)
    audit_parent(db, context, "PARENT_APPROVED_FRIEND_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "approved"}


@router.post("/friend-requests/{request_id}/reject")
def parent_reject_friend_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = reject_friend_request(db, child_id=context.child.id, request_id=request_id)
    audit_parent(db, context, "PARENT_REJECTED_FRIEND_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "rejected"}


@router.post("/chat-requests/{request_id}/approve")
def parent_approve_chat_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = approve_chat_request(db, child_id=context.child.id, request_id=request_id)
    audit_parent(db, context, "PARENT_APPROVED_CHAT_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "approved"}


@router.post("/chat-requests/{request_id}/reject")
def parent_reject_chat_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = reject_chat_request(db, child_id=context.child.id, request_id=request_id)
    audit_parent(db, context, "PARENT_REJECTED_CHAT_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "rejected"}


@router.get("/conversations")
def parent_conversations(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    audit_parent(db, context, "PARENT_VIEWED_CONVERSATIONS")
    db.commit()
    return list_parent_conversations(db, child_id=context.child.id)


@router.get("/conversations/{conversation_id}/messages")
def parent_messages(conversation_id: int, before_id: int | None = Query(default=None), limit: int = Query(default=50, ge=10, le=100), context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    result = list_parent_messages(db, conversation_id=conversation_id, child_id=context.child.id, before_id=before_id, limit=limit)
    audit_parent(db, context, "PARENT_VIEWED_MESSAGES", str(conversation_id))
    db.commit()
    return result


@router.get("/projects")
def parent_projects(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    result = list_parent_projects(db, child_id=context.child.id)
    audit_parent(db, context, "PARENT_VIEWED_PROJECTS")
    db.commit()
    return result


@router.get("/project-invitations")
def parent_project_invitations(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    result = list_parent_project_invitations(db, child_id=context.child.id)
    audit_parent(db, context, "PARENT_VIEWED_PROJECT_INVITATIONS")
    db.commit()
    return result


@router.post("/project-invitations/{invitation_id}/approve")
def parent_approve_project_invitation(invitation_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = approve_project_invitation(db, child_id=context.child.id, invitation_id=invitation_id)
    audit_parent(db, context, "PARENT_APPROVED_PROJECT_INVITATION", str(item.id), {"project_id": item.project_id})
    db.commit()
    return {"status": "approved"}


@router.post("/project-invitations/{invitation_id}/reject")
def parent_reject_project_invitation(invitation_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = reject_project_invitation(db, child_id=context.child.id, invitation_id=invitation_id)
    audit_parent(db, context, "PARENT_REJECTED_PROJECT_INVITATION", str(item.id), {"project_id": item.project_id})
    db.commit()
    return {"status": "rejected"}


@router.post("/blocks/{user_id}")
def parent_block_user(user_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    block_child_contact(db, child_id=context.child.id, target_id=user_id)
    audit_parent(db, context, "PARENT_BLOCKED_USER", str(user_id), {"blocked_user_id": user_id})
    db.commit()
    return {"status": "blocked"}


@router.delete("/friends/{friend_id}")
def parent_remove_friend(friend_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    remove_child_friend(db, child_id=context.child.id, friend_id=friend_id)
    audit_parent(db, context, "PARENT_REMOVED_FRIEND", str(friend_id), {"friend_id": friend_id})
    db.commit()
    return {"status": "removed"}


@router.get("/files/{file_id}/download")
def parent_download_file(file_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    record, path = parent_attachment(db, file_id=file_id, child_id=context.child.id)
    audit_parent(db, context, "PARENT_VIEWED_ATTACHMENT", str(file_id))
    db.commit()
    return FileResponse(path, filename=record.original_name, media_type=record.content_type)
