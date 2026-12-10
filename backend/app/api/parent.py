import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import requires_parental_consent
from backend.app.auth.dependencies import ParentContext, parent_access
from backend.app.auth.models import AuditLog, ParentAccessGrant, ParentAccount, ParentSession, User
from backend.app.auth.schemas import OriginalEmail
from backend.app.auth.security import SESSION_MAX_AGE_SECONDS, SESSION_TTL, email_lookup, hash_password, hash_session_token, login_rate_limited, new_session_token, record_login_attempt, verify_password
from backend.app.api.files import storage_path
from backend.app.api.messaging import serialize_message
from backend.app.db import get_db
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, ChatRequestStatus, Conversation, ConversationMember, Message
from backend.app.projects.models import Project, ProjectInvitation, ProjectInvitationStatus, ProjectMember
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship
from backend.app.core.config import get_settings

router = APIRouter(prefix="/api/v1/parent", tags=["parent-supervision"])


class ParentPasswordSetup(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str = Field(min_length=12, max_length=128)


class ParentLogin(BaseModel):
    email: OriginalEmail
    password: str = Field(min_length=1, max_length=128)


def public_user(user: User | None) -> dict:
    return {"id": user.id, "username": user.username} if user else {"id": None, "username": "Unbekannter Nutzer"}


def audit_parent(db: Session, context: ParentContext, action: str, target_id: str | None = None, details: dict | None = None) -> None:
    payload = {"parent_grant_id": context.grant.id, "child_user_id": context.child.id, **(details or {})}
    db.add(AuditLog(actor_id=None, action=action, target_type="PARENT_SUPERVISION", target_id=target_id or str(context.child.id), details=json.dumps(payload, ensure_ascii=False)))


def child_profile(child: User) -> dict:
    return {
        "id": child.id,
        "username": child.username,
        "age_group": child.age_group,
        "parental_supervision": requires_parental_consent(child.age_group),
        "email_verified": child.email_verified,
        "created_at": child.created_at,
    }


def parent_conversation(db: Session, conversation: Conversation, child_id: int) -> dict:
    members = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation.id)).all()
    participants = [public_user(db.get(User, item.user_id)) for item in members]
    title = conversation.title
    if conversation.kind.value == "PRIVATE":
        other = next((item for item in participants if item["id"] != child_id), None)
        title = other["username"] if other else "Unbekannter Nutzer"
    return {"id": conversation.id, "kind": conversation.kind.value, "title": title, "participants": participants, "created_at": conversation.created_at}


def _valid_grant(token: str, db: Session, require_unused: bool = True) -> tuple[ParentAccessGrant, User]:
    grant = db.scalar(select(ParentAccessGrant).where(ParentAccessGrant.token_hash == hash_session_token(token)))
    now = datetime.now(timezone.utc)
    expires_at = grant.expires_at.replace(tzinfo=timezone.utc) if grant and grant.expires_at.tzinfo is None else (grant.expires_at if grant else None)
    child = db.get(User, grant.child_user_id) if grant else None
    invalid = not grant or grant.revoked_at or not expires_at or expires_at <= now or not child or not child.is_active or not requires_parental_consent(child.age_group)
    if require_unused:
        invalid = invalid or bool(grant and grant.last_used_at)
    if invalid:
        raise HTTPException(410, "Dieser Elternzugriff ist ungültig oder abgelaufen.")
    return grant, child


def create_parent_session(request: Request, response: Response, db: Session, grant: ParentAccessGrant, child: User, action: str) -> None:
    now = datetime.now(timezone.utc)
    raw_session = new_session_token()
    db.add(ParentSession(grant_id=grant.id, token_hash=hash_session_token(raw_session), ip_address=request.client.host if request.client else "unknown", user_agent=request.headers.get("user-agent"), expires_at=now + SESSION_TTL))
    audit_parent(db, ParentContext(grant=grant, session=None, child=child), action)
    response.set_cookie("crafthub_parent_session", "v1." + raw_session, httponly=True, secure=get_settings().environment == "production", samesite="lax", max_age=SESSION_MAX_AGE_SECONDS, path="/")


@router.get("/access")
def open_parent_access(token: str, request: Request, response: Response, db: Session = Depends(get_db)):
    grant, child = _valid_grant(token, db)
    account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(grant.parent_email), ParentAccount.is_active.is_(True)))
    if account and account.password_hash:
        return {"status": "password_login_required", "email": account.email, "child": child_profile(child)}
    return {"status": "password_setup_required", "email": grant.parent_email, "token": token, "child": child_profile(child)}


@router.post("/setup-password")
def setup_parent_password(payload: ParentPasswordSetup, request: Request, response: Response, db: Session = Depends(get_db)):
    grant, child = _valid_grant(payload.token, db)
    if payload.password != payload.password_confirmation:
        raise HTTPException(422, "Die Passwörter stimmen nicht überein.")
    email = grant.parent_email
    account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(email)))
    if account and account.password_hash:
        raise HTTPException(409, "Für diese Eltern-E-Mail existiert bereits ein Elternpasswort. Bitte anmelden.")
    now = datetime.now(timezone.utc)
    if not account:
        account = ParentAccount(email=email)
        db.add(account)
        db.flush()
    account.password_hash = hash_password(payload.password)
    account.password_set_at = now
    account.last_login_at = now
    account.is_active = True
    for item in db.scalars(select(ParentAccessGrant).where(func.lower(ParentAccessGrant.parent_email) == email_lookup(email))).all():
        item.parent_account_id = account.id
    grant.last_used_at = now
    create_parent_session(request, response, db, grant, child, "PARENT_PASSWORD_SET")
    db.commit()
    return {"status": "ok", "message": "Elternpasswort eingerichtet.", "child": child_profile(child)}


@router.post("/login")
def parent_login(payload: ParentLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    provided_email = str(payload.email)
    email = email_lookup(provided_email)
    ip_address = request.client.host if request.client else "unknown"
    if login_rate_limited(db, provided_email, ip_address):
        db.commit()
        raise HTTPException(429, "Zu viele fehlgeschlagene Anmeldeversuche. Bitte später erneut versuchen.")
    account = db.scalar(select(ParentAccount).where(func.lower(ParentAccount.email) == email, ParentAccount.is_active.is_(True)))
    if not account or not account.password_hash or not verify_password(payload.password, account.password_hash):
        record_login_attempt(db, provided_email, ip_address, False)
        db.commit()
        raise HTTPException(401, "Eltern-E-Mail oder Passwort ist nicht korrekt.")
    now = datetime.now(timezone.utc)
    grant = db.scalar(select(ParentAccessGrant).where(ParentAccessGrant.parent_account_id == account.id, ParentAccessGrant.revoked_at.is_(None), ParentAccessGrant.expires_at > now).order_by(ParentAccessGrant.created_at.desc()))
    child = db.get(User, grant.child_user_id) if grant else None
    if not grant or not child or not child.is_active or not requires_parental_consent(child.age_group):
        record_login_attempt(db, provided_email, ip_address, False)
        db.commit()
        raise HTTPException(401, "Für dieses Elternkonto ist derzeit kein gültiger Kinderzugang vorhanden.")
    record_login_attempt(db, provided_email, ip_address, True)
    account.last_login_at = now
    create_parent_session(request, response, db, grant, child, "PARENT_LOGIN_SUCCESS")
    db.commit()
    return {"status": "ok", "message": "Elternaufsicht aktiviert.", "child": child_profile(child)}


@router.post("/logout")
def parent_logout(response: Response, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    session = context.session
    session.revoked_at = datetime.now(timezone.utc)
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
    rows = db.scalars(select(Friendship).where(Friendship.user_id == context.child.id)).all()
    requests = db.scalars(select(FriendRequest).where(or_(FriendRequest.sender_id == context.child.id, FriendRequest.receiver_id == context.child.id), FriendRequest.status == FriendRequestStatus.PENDING)).all()
    chat_requests = db.scalars(select(ChatRequest).where(or_(ChatRequest.sender_id == context.child.id, ChatRequest.receiver_id == context.child.id), ChatRequest.status == ChatRequestStatus.PENDING)).all()
    audit_parent(db, context, "PARENT_VIEWED_CONTACTS")
    db.commit()
    return {
        "friends": [public_user(db.get(User, row.friend_id)) for row in rows],
        "requests": [{"id": row.id, "direction": "outgoing" if row.sender_id == context.child.id else "incoming", "sender": public_user(db.get(User, row.sender_id)), "receiver": public_user(db.get(User, row.receiver_id)), "parent_review_status": row.parent_review_status, "created_at": row.created_at} for row in requests],
        "chat_requests": [{"id": row.id, "conversation_id": row.conversation_id, "direction": "outgoing" if row.sender_id == context.child.id else "incoming", "sender": public_user(db.get(User, row.sender_id)), "receiver": public_user(db.get(User, row.receiver_id)), "parent_review_status": row.parent_review_status, "created_at": row.created_at} for row in chat_requests],
    }


@router.post("/friend-requests/{request_id}/approve")
def parent_approve_friend_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(FriendRequest, request_id)
    if not item or context.child.id not in {item.sender_id, item.receiver_id} or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Freundschaftsanfrage nicht gefunden.")
    if item.parent_review_status != "PENDING":
        raise HTTPException(409, "Diese Anfrage benötigt keine Elternfreigabe oder wurde bereits bearbeitet.")
    item.parent_review_status = "APPROVED"
    audit_parent(db, context, "PARENT_APPROVED_FRIEND_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "approved"}


@router.post("/friend-requests/{request_id}/reject")
def parent_reject_friend_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(FriendRequest, request_id)
    if not item or context.child.id not in {item.sender_id, item.receiver_id} or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Freundschaftsanfrage nicht gefunden.")
    item.status = FriendRequestStatus.REJECTED
    item.parent_review_status = "REJECTED"
    audit_parent(db, context, "PARENT_REJECTED_FRIEND_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "rejected"}


@router.post("/chat-requests/{request_id}/approve")
def parent_approve_chat_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(ChatRequest, request_id)
    if not item or context.child.id not in {item.sender_id, item.receiver_id} or item.status != ChatRequestStatus.PENDING:
        raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    if item.parent_review_status != "PENDING":
        raise HTTPException(409, "Diese Anfrage benötigt keine Elternfreigabe oder wurde bereits bearbeitet.")
    item.parent_review_status = "APPROVED"
    audit_parent(db, context, "PARENT_APPROVED_CHAT_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "approved"}


@router.post("/chat-requests/{request_id}/reject")
def parent_reject_chat_request(request_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(ChatRequest, request_id)
    if not item or context.child.id not in {item.sender_id, item.receiver_id} or item.status != ChatRequestStatus.PENDING:
        raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    item.status = ChatRequestStatus.REJECTED
    item.parent_review_status = "REJECTED"
    audit_parent(db, context, "PARENT_REJECTED_CHAT_REQUEST", str(item.id), {"request_id": item.id})
    db.commit()
    return {"status": "rejected"}


@router.get("/conversations")
def parent_conversations(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    rows = db.scalars(select(Conversation).join(ConversationMember, ConversationMember.conversation_id == Conversation.id).where(ConversationMember.user_id == context.child.id).order_by(Conversation.created_at.desc())).all()
    audit_parent(db, context, "PARENT_VIEWED_CONVERSATIONS")
    db.commit()
    return [parent_conversation(db, row, context.child.id) for row in rows]


@router.get("/conversations/{conversation_id}/messages")
def parent_messages(conversation_id: int, before_id: int | None = Query(default=None), limit: int = Query(default=50, ge=10, le=100), context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if not conversation or not db.scalar(select(ConversationMember.id).where(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == context.child.id)):
        raise HTTPException(404, "Konversation nicht gefunden.")
    query = select(Message).where(Message.conversation_id == conversation_id)
    if before_id is not None:
        query = query.where(Message.id < before_id)
    rows = db.scalars(query.order_by(Message.id.desc()).limit(limit)).all()
    rows.reverse()
    audit_parent(db, context, "PARENT_VIEWED_MESSAGES", str(conversation_id))
    db.commit()
    return [serialize_message(row, db) for row in rows]


@router.get("/projects")
def parent_projects(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    memberships = db.scalars(select(ProjectMember).where(ProjectMember.user_id == context.child.id)).all()
    result = []
    for membership in memberships:
        project = db.get(Project, membership.project_id)
        if not project:
            continue
        members = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)).all()
        result.append({"id": project.id, "name": project.name, "description": project.description, "visibility": project.visibility.value, "role": membership.role.value, "members": [public_user(db.get(User, item.user_id)) | {"project_role": item.role.value} for item in members]})
    audit_parent(db, context, "PARENT_VIEWED_PROJECTS")
    db.commit()
    return result


@router.get("/project-invitations")
def parent_project_invitations(context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    rows = db.scalars(select(ProjectInvitation).where(ProjectInvitation.invitee_id == context.child.id, ProjectInvitation.status == ProjectInvitationStatus.PENDING, ProjectInvitation.parent_review_status == "PENDING").order_by(ProjectInvitation.created_at.desc())).all()
    audit_parent(db, context, "PARENT_VIEWED_PROJECT_INVITATIONS")
    db.commit()
    result = []
    for row in rows:
        project = db.get(Project, row.project_id)
        inviter = db.get(User, row.inviter_id)
        result.append({"id": row.id, "project_id": row.project_id, "project_name": project.name if project else "Projekt", "inviter": public_user(inviter), "role": row.role.value, "created_at": row.created_at})
    return result


@router.post("/project-invitations/{invitation_id}/approve")
def parent_approve_project_invitation(invitation_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(ProjectInvitation, invitation_id)
    if not item or item.invitee_id != context.child.id or item.status != ProjectInvitationStatus.PENDING or item.parent_review_status != "PENDING":
        raise HTTPException(404, "Projekteinladung nicht gefunden.")
    item.parent_review_status = "APPROVED"
    audit_parent(db, context, "PARENT_APPROVED_PROJECT_INVITATION", str(item.id), {"project_id": item.project_id})
    db.commit()
    return {"status": "approved"}


@router.post("/project-invitations/{invitation_id}/reject")
def parent_reject_project_invitation(invitation_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    item = db.get(ProjectInvitation, invitation_id)
    if not item or item.invitee_id != context.child.id or item.status != ProjectInvitationStatus.PENDING or item.parent_review_status != "PENDING":
        raise HTTPException(404, "Projekteinladung nicht gefunden.")
    item.status = ProjectInvitationStatus.REJECTED
    item.parent_review_status = "REJECTED"
    audit_parent(db, context, "PARENT_REJECTED_PROJECT_INVITATION", str(item.id), {"project_id": item.project_id})
    db.commit()
    return {"status": "rejected"}


@router.post("/blocks/{user_id}")
def parent_block_user(user_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target or target.id == context.child.id:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    if not db.scalar(select(Block.id).where(Block.blocker_id == context.child.id, Block.blocked_id == user_id)):
        db.add(Block(blocker_id=context.child.id, blocked_id=user_id))
    db.query(Friendship).filter(or_(and_(Friendship.user_id == context.child.id, Friendship.friend_id == user_id), and_(Friendship.user_id == user_id, Friendship.friend_id == context.child.id))).delete(synchronize_session=False)
    db.query(FriendRequest).filter(FriendRequest.status == FriendRequestStatus.PENDING, or_(and_(FriendRequest.sender_id == context.child.id, FriendRequest.receiver_id == user_id), and_(FriendRequest.sender_id == user_id, FriendRequest.receiver_id == context.child.id))).update({"status": FriendRequestStatus.REJECTED}, synchronize_session=False)
    db.query(ChatRequest).filter(ChatRequest.status == ChatRequestStatus.PENDING, or_(and_(ChatRequest.sender_id == context.child.id, ChatRequest.receiver_id == user_id), and_(ChatRequest.sender_id == user_id, ChatRequest.receiver_id == context.child.id))).update({"status": ChatRequestStatus.REJECTED}, synchronize_session=False)
    audit_parent(db, context, "PARENT_BLOCKED_USER", str(user_id), {"blocked_user_id": user_id})
    db.commit()
    return {"status": "blocked"}


@router.delete("/friends/{friend_id}")
def parent_remove_friend(friend_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    db.query(Friendship).filter(or_(and_(Friendship.user_id == context.child.id, Friendship.friend_id == friend_id), and_(Friendship.user_id == friend_id, Friendship.friend_id == context.child.id))).delete(synchronize_session=False)
    audit_parent(db, context, "PARENT_REMOVED_FRIEND", str(friend_id), {"friend_id": friend_id})
    db.commit()
    return {"status": "removed"}


@router.get("/files/{file_id}/download")
def parent_download_file(file_id: int, context: ParentContext = Depends(parent_access), db: Session = Depends(get_db)):
    record = db.get(StoredFile, file_id)
    shared = db.scalar(select(Message.id).join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id).where(Message.attachment_file_id == file_id, ConversationMember.user_id == context.child.id))
    if not record or not shared:
        raise HTTPException(404, "Datei nicht gefunden.")
    path = storage_path() / record.storage_name
    if not path.is_file():
        raise HTTPException(410, "Datei ist nicht mehr verfügbar.")
    audit_parent(db, context, "PARENT_VIEWED_ATTACHMENT", str(file_id))
    db.commit()
    return FileResponse(path, filename=record.original_name, media_type=record.content_type)
