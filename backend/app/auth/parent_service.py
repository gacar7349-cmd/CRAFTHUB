"""Application services for parent-account access and sessions."""

from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import requires_parental_consent
from backend.app.auth.models import ParentAccessGrant, ParentAccount, ParentSession, User
from backend.app.auth.security import (
    SESSION_TTL,
    email_lookup,
    hash_password,
    hash_session_token,
    login_rate_limited,
    new_session_token,
    record_login_attempt,
    verify_password,
)
from backend.app.files.models import StoredFile
from backend.app.files.service import storage_path
from backend.app.messaging.models import ChatRequest, ChatRequestStatus, Conversation, ConversationMember, Message
from backend.app.messaging.service import serialize_message
from backend.app.projects.models import Project, ProjectInvitation, ProjectInvitationStatus, ProjectMember
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship


def valid_parent_grant(
    db: Session,
    *,
    token: str,
    require_unused: bool = True,
) -> tuple[ParentAccessGrant, User] | None:
    grant = db.scalar(select(ParentAccessGrant).where(ParentAccessGrant.token_hash == hash_session_token(token)))
    now = datetime.now(timezone.utc)
    expires_at = grant.expires_at.replace(tzinfo=timezone.utc) if grant and grant.expires_at.tzinfo is None else (grant.expires_at if grant else None)
    child = db.get(User, grant.child_user_id) if grant else None
    invalid = not grant or grant.revoked_at or not expires_at or expires_at <= now or not child or not child.is_active or not requires_parental_consent(child.age_group)
    if require_unused:
        invalid = invalid or bool(grant and grant.last_used_at)
    return None if invalid else (grant, child)


def require_valid_grant(db: Session, *, token: str) -> tuple[ParentAccessGrant, User]:
    result = valid_parent_grant(db, token=token)
    if not result:
        raise HTTPException(410, "Dieser Elternzugriff ist ungültig oder abgelaufen.")
    return result


def setup_parent_account(
    db: Session,
    *,
    token: str,
    password: str,
    password_confirmation: str,
) -> tuple[ParentAccessGrant, User]:
    grant, child = require_valid_grant(db, token=token)
    if password != password_confirmation:
        raise HTTPException(422, "Die Passwörter stimmen nicht überein.")
    account = find_parent_account(db, grant.parent_email)
    if account and account.password_hash:
        raise HTTPException(409, "Für diese Eltern-E-Mail existiert bereits ein Elternpasswort. Bitte anmelden.")
    now = datetime.now(timezone.utc)
    if not account:
        account = ParentAccount(email=grant.parent_email)
        db.add(account)
        db.flush()
    account.password_hash = hash_password(password)
    account.password_set_at = now
    account.last_login_at = now
    account.is_active = True
    link_parent_grants(db, email=grant.parent_email, parent_account_id=account.id)
    grant.last_used_at = now
    return grant, child


def authenticate_parent(
    db: Session,
    *,
    email: str,
    password: str,
    ip_address: str,
) -> tuple[ParentAccount, ParentAccessGrant, User]:
    if login_rate_limited(db, email, ip_address):
        db.commit()
        raise HTTPException(429, "Zu viele fehlgeschlagene Anmeldeversuche. Bitte später erneut versuchen.")
    account = find_parent_account(db, email, active_only=True)
    if not account or not account.password_hash or not verify_password(password, account.password_hash):
        record_login_attempt(db, email, ip_address, False)
        db.commit()
        raise HTTPException(401, "Eltern-E-Mail oder Passwort ist nicht korrekt.")
    login_grant = latest_login_grant(db, parent_account_id=account.id)
    if not login_grant:
        record_login_attempt(db, email, ip_address, False)
        db.commit()
        raise HTTPException(401, "Für dieses Elternkonto ist derzeit kein gültiger Kinderzugang vorhanden.")
    grant, child = login_grant
    record_login_attempt(db, email, ip_address, True)
    account.last_login_at = datetime.now(timezone.utc)
    return account, grant, child


def find_parent_account(db: Session, email: str, *, active_only: bool = False) -> ParentAccount | None:
    query = select(ParentAccount).where(func.lower(ParentAccount.email) == email_lookup(email))
    if active_only:
        query = query.where(ParentAccount.is_active.is_(True))
    return db.scalar(query)


def link_parent_grants(db: Session, *, email: str, parent_account_id: int) -> None:
    grants = db.scalars(
        select(ParentAccessGrant).where(func.lower(ParentAccessGrant.parent_email) == email_lookup(email))
    ).all()
    for grant in grants:
        grant.parent_account_id = parent_account_id


def latest_login_grant(db: Session, *, parent_account_id: int) -> tuple[ParentAccessGrant, User] | None:
    now = datetime.now(timezone.utc)
    grant = db.scalar(
        select(ParentAccessGrant)
        .where(
            ParentAccessGrant.parent_account_id == parent_account_id,
            ParentAccessGrant.revoked_at.is_(None),
            ParentAccessGrant.expires_at > now,
        )
        .order_by(ParentAccessGrant.created_at.desc())
    )
    child = db.get(User, grant.child_user_id) if grant else None
    if not grant or not child or not child.is_active or not requires_parental_consent(child.age_group):
        return None
    return grant, child


def create_parent_session(
    db: Session,
    *,
    grant: ParentAccessGrant,
    ip_address: str,
    user_agent: str | None,
) -> tuple[str, ParentSession]:
    now = datetime.now(timezone.utc)
    raw_session = new_session_token()
    session = ParentSession(
        grant_id=grant.id,
        token_hash=hash_session_token(raw_session),
        ip_address=ip_address,
        user_agent=user_agent,
        expires_at=now + SESSION_TTL,
    )
    db.add(session)
    return raw_session, session


def revoke_parent_session(session: ParentSession, *, now: datetime | None = None) -> None:
    session.revoked_at = now or datetime.now(timezone.utc)


def parent_attachment(db: Session, *, file_id: int, child_id: int) -> tuple[StoredFile, Path]:
    record = db.get(StoredFile, file_id)
    shared = db.scalar(
        select(Message.id)
        .join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id)
        .where(
            Message.attachment_file_id == file_id,
            ConversationMember.user_id == child_id,
        )
    )
    if not record or not shared:
        raise HTTPException(404, "Datei nicht gefunden.")
    path = storage_path() / record.storage_name
    if not path.is_file():
        raise HTTPException(410, "Datei ist nicht mehr verfügbar.")
    return record, path


def public_user(user: User | None) -> dict:
    return {"id": user.id, "username": user.username} if user else {"id": None, "username": "Unbekannter Nutzer"}


def child_profile(child: User) -> dict:
    return {
        "id": child.id,
        "username": child.username,
        "age_group": child.age_group,
        "parental_supervision": requires_parental_consent(child.age_group),
        "email_verified": child.email_verified,
        "created_at": child.created_at,
    }


def parent_conversation(db: Session, conversation: Conversation, *, child_id: int) -> dict:
    members = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation.id)).all()
    participants = [public_user(db.get(User, item.user_id)) for item in members]
    title = conversation.title
    if conversation.kind.value == "PRIVATE":
        other = next((item for item in participants if item["id"] != child_id), None)
        title = other["username"] if other else "Unbekannter Nutzer"
    return {
        "id": conversation.id,
        "kind": conversation.kind.value,
        "title": title,
        "participants": participants,
        "created_at": conversation.created_at,
    }


def list_parent_contacts(db: Session, *, child_id: int) -> dict:
    friendships = db.scalars(select(Friendship).where(Friendship.user_id == child_id)).all()
    requests = db.scalars(
        select(FriendRequest).where(
            or_(FriendRequest.sender_id == child_id, FriendRequest.receiver_id == child_id),
            FriendRequest.status == FriendRequestStatus.PENDING,
        )
    ).all()
    chat_requests = db.scalars(
        select(ChatRequest).where(
            or_(ChatRequest.sender_id == child_id, ChatRequest.receiver_id == child_id),
            ChatRequest.status == ChatRequestStatus.PENDING,
        )
    ).all()
    return {
        "friends": [public_user(db.get(User, row.friend_id)) for row in friendships],
        "requests": [
            {
                "id": row.id,
                "direction": "outgoing" if row.sender_id == child_id else "incoming",
                "sender": public_user(db.get(User, row.sender_id)),
                "receiver": public_user(db.get(User, row.receiver_id)),
                "parent_review_status": row.parent_review_status,
                "created_at": row.created_at,
            }
            for row in requests
        ],
        "chat_requests": [
            {
                "id": row.id,
                "conversation_id": row.conversation_id,
                "direction": "outgoing" if row.sender_id == child_id else "incoming",
                "sender": public_user(db.get(User, row.sender_id)),
                "receiver": public_user(db.get(User, row.receiver_id)),
                "parent_review_status": row.parent_review_status,
                "created_at": row.created_at,
            }
            for row in chat_requests
        ],
    }


def list_parent_conversations(db: Session, *, child_id: int) -> list[dict]:
    rows = db.scalars(
        select(Conversation)
        .join(ConversationMember, ConversationMember.conversation_id == Conversation.id)
        .where(ConversationMember.user_id == child_id)
        .order_by(Conversation.created_at.desc())
    ).all()
    return [parent_conversation(db, row, child_id=child_id) for row in rows]


def list_parent_messages(
    db: Session,
    *,
    conversation_id: int,
    child_id: int,
    before_id: int | None,
    limit: int,
) -> list[dict]:
    has_access = db.scalar(
        select(ConversationMember.id).where(
            ConversationMember.conversation_id == conversation_id,
            ConversationMember.user_id == child_id,
        )
    )
    if not has_access:
        raise HTTPException(404, "Konversation nicht gefunden.")
    query = select(Message).where(Message.conversation_id == conversation_id)
    if before_id is not None:
        query = query.where(Message.id < before_id)
    rows = db.scalars(query.order_by(Message.id.desc()).limit(limit)).all()
    rows.reverse()
    return [serialize_message(row, db) for row in rows]


def list_parent_projects(db: Session, *, child_id: int) -> list[dict]:
    memberships = db.scalars(select(ProjectMember).where(ProjectMember.user_id == child_id)).all()
    result = []
    for membership in memberships:
        project = db.get(Project, membership.project_id)
        if not project:
            continue
        members = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)).all()
        result.append({
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "visibility": project.visibility.value,
            "role": membership.role.value,
            "members": [public_user(db.get(User, item.user_id)) | {"project_role": item.role.value} for item in members],
        })
    return result


def list_parent_project_invitations(db: Session, *, child_id: int) -> list[dict]:
    rows = db.scalars(
        select(ProjectInvitation)
        .where(
            ProjectInvitation.invitee_id == child_id,
            ProjectInvitation.status == ProjectInvitationStatus.PENDING,
            ProjectInvitation.parent_review_status == "PENDING",
        )
        .order_by(ProjectInvitation.created_at.desc())
    ).all()
    result = []
    for row in rows:
        project = db.get(Project, row.project_id)
        inviter = db.get(User, row.inviter_id)
        result.append({
            "id": row.id,
            "project_id": row.project_id,
            "project_name": project.name if project else "Projekt",
            "inviter": public_user(inviter),
            "role": row.role.value,
            "created_at": row.created_at,
        })
    return result


def approve_friend_request(db: Session, *, child_id: int, request_id: int) -> FriendRequest:
    item = db.get(FriendRequest, request_id)
    if not item or child_id not in {item.sender_id, item.receiver_id} or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Freundschaftsanfrage nicht gefunden.")
    if item.parent_review_status != "PENDING":
        raise HTTPException(409, "Diese Anfrage benötigt keine Elternfreigabe oder wurde bereits bearbeitet.")
    item.parent_review_status = "APPROVED"
    return item


def reject_friend_request(db: Session, *, child_id: int, request_id: int) -> FriendRequest:
    item = db.get(FriendRequest, request_id)
    if not item or child_id not in {item.sender_id, item.receiver_id} or item.status != FriendRequestStatus.PENDING:
        raise HTTPException(404, "Freundschaftsanfrage nicht gefunden.")
    item.status = FriendRequestStatus.REJECTED
    item.parent_review_status = "REJECTED"
    return item


def approve_chat_request(db: Session, *, child_id: int, request_id: int) -> ChatRequest:
    item = db.get(ChatRequest, request_id)
    if not item or child_id not in {item.sender_id, item.receiver_id} or item.status != ChatRequestStatus.PENDING:
        raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    if item.parent_review_status != "PENDING":
        raise HTTPException(409, "Diese Anfrage benötigt keine Elternfreigabe oder wurde bereits bearbeitet.")
    item.parent_review_status = "APPROVED"
    return item


def reject_chat_request(db: Session, *, child_id: int, request_id: int) -> ChatRequest:
    item = db.get(ChatRequest, request_id)
    if not item or child_id not in {item.sender_id, item.receiver_id} or item.status != ChatRequestStatus.PENDING:
        raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    item.status = ChatRequestStatus.REJECTED
    item.parent_review_status = "REJECTED"
    return item


def approve_project_invitation(db: Session, *, child_id: int, invitation_id: int) -> ProjectInvitation:
    item = db.get(ProjectInvitation, invitation_id)
    if not item or item.invitee_id != child_id or item.status != ProjectInvitationStatus.PENDING or item.parent_review_status != "PENDING":
        raise HTTPException(404, "Projekteinladung nicht gefunden.")
    item.parent_review_status = "APPROVED"
    return item


def reject_project_invitation(db: Session, *, child_id: int, invitation_id: int) -> ProjectInvitation:
    item = db.get(ProjectInvitation, invitation_id)
    if not item or item.invitee_id != child_id or item.status != ProjectInvitationStatus.PENDING or item.parent_review_status != "PENDING":
        raise HTTPException(404, "Projekteinladung nicht gefunden.")
    item.status = ProjectInvitationStatus.REJECTED
    item.parent_review_status = "REJECTED"
    return item


def block_child_contact(db: Session, *, child_id: int, target_id: int) -> None:
    target = db.get(User, target_id)
    if not target or target.id == child_id:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    if not db.scalar(select(Block.id).where(Block.blocker_id == child_id, Block.blocked_id == target_id)):
        db.add(Block(blocker_id=child_id, blocked_id=target_id))
    db.query(Friendship).filter(or_(
        and_(Friendship.user_id == child_id, Friendship.friend_id == target_id),
        and_(Friendship.user_id == target_id, Friendship.friend_id == child_id),
    )).delete(synchronize_session=False)
    db.query(FriendRequest).filter(
        FriendRequest.status == FriendRequestStatus.PENDING,
        or_(
            and_(FriendRequest.sender_id == child_id, FriendRequest.receiver_id == target_id),
            and_(FriendRequest.sender_id == target_id, FriendRequest.receiver_id == child_id),
        ),
    ).update({"status": FriendRequestStatus.REJECTED}, synchronize_session=False)
    db.query(ChatRequest).filter(
        ChatRequest.status == ChatRequestStatus.PENDING,
        or_(
            and_(ChatRequest.sender_id == child_id, ChatRequest.receiver_id == target_id),
            and_(ChatRequest.sender_id == target_id, ChatRequest.receiver_id == child_id),
        ),
    ).update({"status": ChatRequestStatus.REJECTED}, synchronize_session=False)


def remove_child_friend(db: Session, *, child_id: int, friend_id: int) -> None:
    db.query(Friendship).filter(or_(
        and_(Friendship.user_id == child_id, Friendship.friend_id == friend_id),
        and_(Friendship.user_id == friend_id, Friendship.friend_id == child_id),
    )).delete(synchronize_session=False)
