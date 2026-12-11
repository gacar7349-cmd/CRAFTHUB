"""Business rules and serializers shared by HTTP and WebSocket messaging."""

from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import WebSocket
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.app.auth.age import (
    group_requires_moderation,
    private_contact_forbidden,
    requires_parental_consent,
)
from backend.app.auth.models import User, UserSession
from backend.app.auth.security import fixed_session_expiry, hash_session_token, read_session
from backend.app.core.config import get_settings
from backend.app.files.service import remove_storage_file
from backend.app.files.models import StoredFile
from backend.app.messaging.models import (
    ChatRequest,
    ChatRequestStatus,
    Conversation,
    ConversationMember,
    ConversationType,
    Message,
    MessageReaction,
    PinnedMessage,
)
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus
from backend.app.social.service import is_blocked


def member(db: Session, conversation_id: int, user_id: int) -> bool:
    return db.scalar(
        select(ConversationMember.id).where(
            and_(
                ConversationMember.conversation_id == conversation_id,
                ConversationMember.user_id == user_id,
            )
        )
    ) is not None


def chat_ready(db: Session, conversation_id: int, user_id: int) -> bool:
    if not member(db, conversation_id, user_id):
        return False
    if db.scalar(
        select(ChatRequest.id).where(
            ChatRequest.conversation_id == conversation_id,
            or_(
                ChatRequest.status == ChatRequestStatus.PENDING,
                ChatRequest.parent_review_status == "PENDING",
            ),
        )
    ) is not None:
        return False

    members = db.scalars(
        select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)
    ).all()
    people = [db.get(User, item.user_id) for item in members]
    people = [person for person in people if person]
    if any(
        requires_parental_consent(person.age_group) and not person.parental_consent_verified
        for person in people
    ):
        return False

    conversation = db.get(Conversation, conversation_id)
    age_groups = [person.age_group for person in people]
    if conversation and conversation.kind == ConversationType.GROUP and group_requires_moderation(age_groups):
        return False
    if (
        conversation
        and conversation.kind == ConversationType.PRIVATE
        and len(age_groups) == 2
        and private_contact_forbidden(age_groups[0], age_groups[1])
    ):
        return False
    if conversation and conversation.kind == ConversationType.PRIVATE and len(people) == 2:
        has_supervised_child = any(requires_parental_consent(person.age_group) for person in people)
        has_adult = any(person.age_group == "ADULT_18_PLUS" for person in people)
        if has_supervised_child and has_adult:
            user_ids = [person.id for person in people]
            approved_friendship = db.scalar(
                select(FriendRequest.id).where(
                    FriendRequest.status == FriendRequestStatus.ACCEPTED,
                    FriendRequest.parent_review_status == "APPROVED",
                    FriendRequest.sender_id.in_(user_ids),
                    FriendRequest.receiver_id.in_(user_ids),
                )
            )
            approved_chat = db.scalar(
                select(ChatRequest.id).where(
                    ChatRequest.status == ChatRequestStatus.ACCEPTED,
                    ChatRequest.parent_review_status == "APPROVED",
                    ChatRequest.sender_id.in_(user_ids),
                    ChatRequest.receiver_id.in_(user_ids),
                )
            )
            if not approved_friendship and not approved_chat:
                return False

    other_ids = select(ConversationMember.user_id).where(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id != user_id,
    )
    return db.scalar(
        select(Block.id).where(
            or_(
                and_(Block.blocker_id == user_id, Block.blocked_id.in_(other_ids)),
                and_(Block.blocked_id == user_id, Block.blocker_id.in_(other_ids)),
            )
        )
    ) is None


def serialize_message(message: Message, db: Session) -> dict:
    sender = db.get(User, message.sender_id)
    reactions = db.scalars(select(MessageReaction).where(MessageReaction.message_id == message.id)).all()
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_id": message.sender_id,
        "sender_username": sender.username if sender else "unknown",
        "body": "[Nachricht gelöscht]" if message.deleted_at else message.body,
        "created_at": message.created_at,
        "edited_at": message.edited_at,
        "reactions": [{"emoji": item.emoji, "user_id": item.user_id} for item in reactions],
        "pinned": db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message.id)) is not None,
        "attachment": {
            "id": attachment.id,
            "name": attachment.original_name,
            "size": attachment.size,
            "content_type": attachment.content_type,
        } if attachment else None,
    }


def websocket_origin_allowed(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    origin = origin.rstrip("/")
    settings = get_settings()
    if origin in {value.rstrip("/") for value in settings.cors_origins}:
        return True
    parsed = urlparse(origin)
    origin_host = parsed.netloc.lower()
    forwarded_host = websocket.headers.get("x-forwarded-host", "").split(",", 1)[0].strip().lower()
    request_host = websocket.headers.get("host", "").lower()
    return bool(origin_host and origin_host in {forwarded_host, request_host})


def websocket_user(db: Session, value: str | None) -> User | None:
    """Resolve the current cookie session for a browser WebSocket handshake."""
    if not value:
        return None
    if value.startswith("v2."):
        session = db.scalar(
            select(UserSession).where(
                UserSession.token_hash == hash_session_token(value[3:]),
                UserSession.revoked_at.is_(None),
            )
        )
        if not session or fixed_session_expiry(session.created_at, session.expires_at) <= datetime.now(timezone.utc):
            return None
        return db.get(User, session.user_id)
    user_id = read_session(value)
    return db.get(User, user_id) if user_id else None


def websocket_access_is_current(
    db: Session,
    value: str | None,
    conversation_id: int,
    user_id: int,
) -> bool:
    """Re-check session, account status and chat policy during a live connection."""
    user = websocket_user(db, value)
    return bool(user and user.is_active and user.id == user_id and chat_ready(db, conversation_id, user_id))


def is_member(db: Session, conversation_id: int, user_id: int) -> bool:
    return member(db, conversation_id, user_id)


def can_manage(db: Session, conversation_id: int, user: User) -> bool:
    conversation = db.get(Conversation, conversation_id)
    return bool(conversation and (conversation.created_by == user.id or user.role in {"OWNER", "ADMIN"}))


def message_for(db: Session, message: Message) -> dict:
    """Serialize a message for message-control responses and events."""
    sender = db.get(User, message.sender_id)
    reactions = db.scalars(select(MessageReaction).where(MessageReaction.message_id == message.id)).all()
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_id": message.sender_id,
        "sender_username": sender.username if sender else None,
        "body": "[Nachricht gelöscht]" if message.deleted_at else message.body,
        "created_at": message.created_at,
        "edited_at": message.edited_at,
        "reactions": [{"emoji": item.emoji, "user_id": item.user_id} for item in reactions],
        "pinned": db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message.id)) is not None,
        "attachment": {
            "id": attachment.id,
            "name": attachment.original_name,
            "size": attachment.size,
            "content_type": attachment.content_type,
        } if attachment else None,
    }


def list_members(db: Session, *, conversation_id: int) -> list[dict]:
    rows = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)).all()
    return [
        {"user_id": row.user_id, "username": db.get(User, row.user_id).username, "joined_at": row.joined_at}
        for row in rows
    ]


def add_member(db: Session, *, conversation_id: int, target_id: int, user: User) -> dict:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or conversation.kind != ConversationType.GROUP:
        raise HTTPException(404, "Gruppe nicht gefunden.")
    if not can_manage(db, conversation_id, user):
        raise HTTPException(403, "Gruppenverwaltung erforderlich.")
    target = db.get(User, target_id)
    if not target or not target.is_active:
        raise HTTPException(404, "Benutzer nicht gefunden.")
    if not chat_ready(db, conversation_id, user.id):
        raise HTTPException(403, "Kein Zugriff.")
    if is_blocked(db, user.id, target_id):
        raise HTTPException(403, "Nutzer ist blockiert.")
    if is_member(db, conversation_id, target_id):
        raise HTTPException(409, "Benutzer ist bereits Mitglied.")
    current_members = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)).all()
    ages = [member_user.age_group for row in current_members if (member_user := db.get(User, row.user_id))]
    ages.append(target.age_group)
    if group_requires_moderation(ages):
        raise HTTPException(403, "Diese Gruppe benötigt einen moderierten Bereich.")
    db.add(ConversationMember(conversation_id=conversation_id, user_id=target_id))
    db.commit()
    return {"status": "added", "user_id": target_id}


def remove_member(db: Session, *, conversation_id: int, target_id: int, user: User) -> dict:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(404, "Konversation nicht gefunden.")
    if not chat_ready(db, conversation_id, user.id):
        raise HTTPException(403, "Kein Zugriff.")
    if target_id != user.id and not can_manage(db, conversation_id, user):
        raise HTTPException(403, "Gruppenverwaltung erforderlich.")
    if conversation.created_by == target_id:
        raise HTTPException(409, "Der Gruppenersteller kann nicht entfernt werden.")
    db.query(ConversationMember).filter(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id == target_id,
    ).delete(synchronize_session=False)
    db.commit()
    return {"status": "removed"}


def edit_message(db: Session, *, conversation_id: int, message_id: int, body: str, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    if message.sender_id != user.id:
        raise HTTPException(403, "Nur eigene Nachrichten können bearbeitet werden.")
    message.body = body.strip()
    message.edited_at = datetime.now(timezone.utc)
    db.commit()
    return message_for(db, message)


def delete_message(db: Session, *, conversation_id: int, message_id: int, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    if message.sender_id != user.id and user.role not in {"OWNER", "ADMIN"}:
        raise HTTPException(403, "Keine Berechtigung.")
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    if attachment:
        db.delete(attachment)
        message.attachment_file_id = None
    message.deleted_at = datetime.now(timezone.utc)
    db.commit()
    if attachment:
        remove_storage_file(attachment)
    return {"status": "deleted", "message": message_for(db, message)}


def add_reaction(db: Session, *, conversation_id: int, message_id: int, emoji: str, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    if not db.scalar(select(MessageReaction.id).where(
        MessageReaction.message_id == message_id,
        MessageReaction.user_id == user.id,
        MessageReaction.emoji == emoji,
    )):
        db.add(MessageReaction(message_id=message_id, user_id=user.id, emoji=emoji))
        db.commit()
    return message_for(db, message)


def remove_reaction(db: Session, *, conversation_id: int, message_id: int, emoji: str, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    db.query(MessageReaction).filter(
        MessageReaction.message_id == message_id,
        MessageReaction.user_id == user.id,
        MessageReaction.emoji == emoji,
    ).delete(synchronize_session=False)
    db.commit()
    return {"status": "removed", "message": message_for(db, message)}


def pin_message(db: Session, *, conversation_id: int, message_id: int, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    if not db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message_id)):
        db.add(PinnedMessage(message_id=message_id, pinned_by=user.id))
        db.commit()
    return {"status": "pinned", "message": message_for(db, message)}


def unpin_message(db: Session, *, conversation_id: int, message_id: int, user: User) -> dict:
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id):
        raise HTTPException(404, "Nachricht nicht gefunden.")
    pinned = db.scalar(select(PinnedMessage).where(PinnedMessage.message_id == message_id))
    if not pinned:
        return {"status": "unpinned"}
    if pinned.pinned_by != user.id and not can_manage(db, conversation_id, user):
        raise HTTPException(403, "Keine Berechtigung.")
    db.delete(pinned)
    db.commit()
    return {"status": "unpinned", "message": message_for(db, message)}
