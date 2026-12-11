from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.age import group_requires_moderation
from backend.app.api.messaging import chat_ready, manager
from backend.app.auth.models import User
from backend.app.api.files import remove_storage_file
from backend.app.files.models import StoredFile
from backend.app.db import get_db
from backend.app.messaging.models import Conversation, ConversationMember, Message, MessageReaction, PinnedMessage, ConversationType
from backend.app.social.models import Block

router = APIRouter(prefix="/api/v1", tags=["messaging-controls"])

class MessageEdit(BaseModel):
    body: str = Field(min_length=1, max_length=10000)

class Reaction(BaseModel):
    emoji: str = Field(min_length=1, max_length=32)

def is_member(db: Session, conversation_id: int, user_id: int) -> bool:
    return db.scalar(select(ConversationMember.id).where(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id)) is not None

def can_manage(db: Session, conversation_id: int, user: User) -> bool:
    conversation = db.get(Conversation, conversation_id)
    return bool(conversation and (conversation.created_by == user.id or user.role in {"OWNER", "ADMIN"}))

def message_for(db: Session, message: Message) -> dict:
    sender = db.get(User, message.sender_id)
    reactions = db.scalars(select(MessageReaction).where(MessageReaction.message_id == message.id)).all()
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    return {"id": message.id, "conversation_id": message.conversation_id, "sender_id": message.sender_id, "sender_username": sender.username if sender else None, "body": "[Nachricht gelöscht]" if message.deleted_at else message.body, "created_at": message.created_at, "edited_at": message.edited_at, "reactions": [{"emoji": r.emoji, "user_id": r.user_id} for r in reactions], "pinned": db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message.id)) is not None, "attachment": {"id": attachment.id, "name": attachment.original_name, "size": attachment.size, "content_type": attachment.content_type} if attachment else None}

@router.get("/conversations/{conversation_id}/members")
def list_members(conversation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Kein Zugriff.")
    rows = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)).all()
    return [{"user_id": row.user_id, "username": db.get(User, row.user_id).username, "joined_at": row.joined_at} for row in rows]

@router.post("/conversations/{conversation_id}/members/{user_id}")
def add_member(conversation_id: int, user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if not conversation or conversation.kind != ConversationType.GROUP: raise HTTPException(404, "Gruppe nicht gefunden.")
    if not can_manage(db, conversation_id, user): raise HTTPException(403, "Gruppenverwaltung erforderlich.")
    target = db.get(User, user_id)
    if not target or not target.is_active: raise HTTPException(404, "Benutzer nicht gefunden.")
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Kein Zugriff.")
    if db.scalar(select(Block.id).where(or_(and_(Block.blocker_id == user.id, Block.blocked_id == user_id), and_(Block.blocker_id == user_id, Block.blocked_id == user.id)))): raise HTTPException(403, "Nutzer ist blockiert.")
    if is_member(db, conversation_id, user_id): raise HTTPException(409, "Benutzer ist bereits Mitglied.")
    current_members = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)).all()
    ages = []
    for row in current_members:
        member_user = db.get(User, row.user_id)
        if member_user:
            ages.append(member_user.age_group)
    ages.append(target.age_group)
    if group_requires_moderation(ages): raise HTTPException(403, "Diese Gruppe benötigt einen moderierten Bereich.")
    db.add(ConversationMember(conversation_id=conversation_id, user_id=user_id)); db.commit()
    return {"status": "added", "user_id": user_id}

@router.delete("/conversations/{conversation_id}/members/{user_id}")
def remove_member(conversation_id: int, user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if not conversation: raise HTTPException(404, "Konversation nicht gefunden.")
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Kein Zugriff.")
    if user_id != user.id and not can_manage(db, conversation_id, user): raise HTTPException(403, "Gruppenverwaltung erforderlich.")
    if conversation.created_by == user_id: raise HTTPException(409, "Der Gruppenersteller kann nicht entfernt werden.")
    db.query(ConversationMember).filter(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id).delete(synchronize_session=False); db.commit()
    return {"status": "removed"}

@router.patch("/conversations/{conversation_id}/messages/{message_id}")
async def edit_message(conversation_id: int, message_id: int, payload: MessageEdit, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    if message.sender_id != user.id: raise HTTPException(403, "Nur eigene Nachrichten können bearbeitet werden.")
    message.body = payload.body.strip(); message.edited_at = datetime.now(timezone.utc); db.commit()
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return result

@router.delete("/conversations/{conversation_id}/messages/{message_id}")
async def delete_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    if message.sender_id != user.id and user.role not in {"OWNER", "ADMIN"}: raise HTTPException(403, "Keine Berechtigung.")
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    attachment_path_record = attachment
    if attachment:
        db.delete(attachment)
        message.attachment_file_id = None
    message.deleted_at = datetime.now(timezone.utc); db.commit()
    if attachment_path_record:
        remove_storage_file(attachment_path_record)
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return {"status": "deleted", "message": result}

@router.post("/conversations/{conversation_id}/messages/{message_id}/reactions")
async def add_reaction(conversation_id: int, message_id: int, payload: Reaction, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    if not db.scalar(select(MessageReaction.id).where(MessageReaction.message_id == message_id, MessageReaction.user_id == user.id, MessageReaction.emoji == payload.emoji)):
        db.add(MessageReaction(message_id=message_id, user_id=user.id, emoji=payload.emoji)); db.commit()
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return result

@router.delete("/conversations/{conversation_id}/messages/{message_id}/reactions/{emoji}")
async def remove_reaction(conversation_id: int, message_id: int, emoji: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    db.query(MessageReaction).filter(MessageReaction.message_id == message_id, MessageReaction.user_id == user.id, MessageReaction.emoji == emoji).delete(synchronize_session=False); db.commit()
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return {"status": "removed", "message": result}

@router.post("/conversations/{conversation_id}/messages/{message_id}/pin")
async def pin_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    if not db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message_id)):
        db.add(PinnedMessage(message_id=message_id, pinned_by=user.id)); db.commit()
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return {"status": "pinned", "message": result}

@router.delete("/conversations/{conversation_id}/messages/{message_id}/pin")
async def unpin_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message or message.conversation_id != conversation_id or not chat_ready(db, conversation_id, user.id): raise HTTPException(404, "Nachricht nicht gefunden.")
    pinned = db.scalar(select(PinnedMessage).where(PinnedMessage.message_id == message_id))
    if not pinned: return {"status": "unpinned"}
    if pinned.pinned_by != user.id and not can_manage(db, conversation_id, user): raise HTTPException(403, "Keine Berechtigung.")
    db.delete(pinned); db.commit()
    result = message_for(db, message)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return {"status": "unpinned", "message": result}
