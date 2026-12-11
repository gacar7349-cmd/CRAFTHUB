from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, desc, func, or_, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.age import group_requires_moderation, private_contact_forbidden, requires_parent_contact_review, requires_parental_consent
from backend.app.auth.models import User, UserSession
from backend.app.auth.security import fixed_session_expiry, hash_session_token, read_session
from backend.app.api.files import remove_storage_file, store_upload
from backend.app.db import SessionLocal, get_db
from backend.app.core.config import get_settings
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, ChatRequestStatus, Conversation, ConversationMember, ConversationType, Message, MessageReaction, PinnedMessage
from backend.app.social.models import Block, FriendRequest, FriendRequestStatus, Friendship

router = APIRouter(prefix="/api/v1", tags=["messaging"])
v2_router = APIRouter(prefix="/api/v2", tags=["messaging-v2"])

class NewMessage(BaseModel):
    body: str = Field(min_length=1, max_length=10000)

class NewGroup(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    member_ids: list[int] = Field(default_factory=list)

class ConnectionManager:
    def __init__(self): self.connections: dict[int, set[WebSocket]] = {}
    async def connect(self, conversation_id: int, websocket: WebSocket):
        await websocket.accept(); self.connections.setdefault(conversation_id, set()).add(websocket)
    def disconnect(self, conversation_id: int, websocket: WebSocket):
        connections = self.connections.get(conversation_id)
        if not connections:
            return
        connections.discard(websocket)
        if not connections:
            self.connections.pop(conversation_id, None)
    async def broadcast(self, conversation_id: int, payload: dict):
        dead = []
        encoded = jsonable_encoder(payload)
        for websocket in self.connections.get(conversation_id, set()):
            try: await websocket.send_json(encoded)
            except Exception: dead.append(websocket)
        for websocket in dead: self.disconnect(conversation_id, websocket)

manager = ConnectionManager()

def member(db: Session, conversation_id: int, user_id: int) -> bool:
    return db.scalar(select(ConversationMember.id).where(and_(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id))) is not None

def chat_ready(db: Session, conversation_id: int, user_id: int) -> bool:
    if not member(db, conversation_id, user_id) or db.scalar(select(ChatRequest.id).where(ChatRequest.conversation_id == conversation_id, or_(ChatRequest.status == ChatRequestStatus.PENDING, ChatRequest.parent_review_status == "PENDING"))) is not None:
        return False
    members = db.scalars(select(ConversationMember).where(ConversationMember.conversation_id == conversation_id)).all()
    people = [db.get(User, item.user_id) for item in members]
    people = [person for person in people if person]
    if any(requires_parental_consent(person.age_group) and not person.parental_consent_verified for person in people):
        return False
    conversation = db.get(Conversation, conversation_id)
    age_groups = [person.age_group for person in people]
    if conversation and conversation.kind == ConversationType.GROUP and group_requires_moderation(age_groups):
        return False
    if conversation and conversation.kind == ConversationType.PRIVATE and len(age_groups) == 2 and private_contact_forbidden(age_groups[0], age_groups[1]):
        return False
    if conversation and conversation.kind == ConversationType.PRIVATE and len(people) == 2:
        has_supervised_child = any(requires_parental_consent(person.age_group) for person in people)
        has_adult = any(person.age_group == "ADULT_18_PLUS" for person in people)
        if has_supervised_child and has_adult:
            user_ids = [person.id for person in people]
            approved_friendship = db.scalar(select(FriendRequest.id).where(FriendRequest.status == FriendRequestStatus.ACCEPTED, FriendRequest.parent_review_status == "APPROVED", FriendRequest.sender_id.in_(user_ids), FriendRequest.receiver_id.in_(user_ids)))
            approved_chat = db.scalar(select(ChatRequest.id).where(ChatRequest.status == ChatRequestStatus.ACCEPTED, ChatRequest.parent_review_status == "APPROVED", ChatRequest.sender_id.in_(user_ids), ChatRequest.receiver_id.in_(user_ids)))
            if not approved_friendship and not approved_chat:
                return False
    other_ids = select(ConversationMember.user_id).where(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id != user_id)
    return db.scalar(select(Block.id).where(or_(and_(Block.blocker_id == user_id, Block.blocked_id.in_(other_ids)), and_(Block.blocked_id == user_id, Block.blocker_id.in_(other_ids))))) is None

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

def serialize_message(message: Message, db: Session) -> dict:
    sender = db.get(User, message.sender_id)
    reactions = db.scalars(select(MessageReaction).where(MessageReaction.message_id == message.id)).all()
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    return {"id": message.id, "conversation_id": message.conversation_id, "sender_id": message.sender_id, "sender_username": sender.username if sender else "unknown", "body": "[Nachricht gelöscht]" if message.deleted_at else message.body, "created_at": message.created_at, "edited_at": message.edited_at, "reactions": [{"emoji": item.emoji, "user_id": item.user_id} for item in reactions], "pinned": db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message.id)) is not None, "attachment": {"id": attachment.id, "name": attachment.original_name, "size": attachment.size, "content_type": attachment.content_type} if attachment else None}

@router.post("/conversations/private/{user_id}")
def private_conversation(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if user_id == user.id or not target: raise HTTPException(404, "Zielnutzer nicht gefunden.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified: raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if private_contact_forbidden(user.age_group, target.age_group): raise HTTPException(403, "Dieser private Chat ist für diese Altersgruppe nicht freigegeben.")
    recent_requests = db.scalar(select(func.count(ChatRequest.id)).where(ChatRequest.sender_id == user.id, ChatRequest.created_at >= datetime.now(timezone.utc) - timedelta(minutes=10))) or 0
    if recent_requests >= 20: raise HTTPException(429, "Zu viele Chat-Anfragen. Bitte später erneut versuchen.")
    if db.scalar(select(Block.id).where(or_(and_(Block.blocker_id == user.id, Block.blocked_id == user_id), and_(Block.blocker_id == user_id, Block.blocked_id == user.id)))):
        raise HTTPException(403, "Dieser Kontakt ist blockiert.")
    query = select(Conversation).join(ConversationMember, ConversationMember.conversation_id == Conversation.id).where(Conversation.kind == ConversationType.PRIVATE, ConversationMember.user_id == user.id)
    existing_request = db.scalar(select(ChatRequest).where(ChatRequest.sender_id == user.id, ChatRequest.receiver_id == user_id, ChatRequest.status == ChatRequestStatus.PENDING))
    if existing_request:
        return {"id": existing_request.conversation_id, "kind": ConversationType.PRIVATE.value, "status": "pending", "request_id": existing_request.id, "parent_review_pending": existing_request.parent_review_status == "PENDING", "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}
    for conversation in db.scalars(query).all():
        if member(db, conversation.id, user_id):
            pending = db.scalar(select(ChatRequest).where(ChatRequest.conversation_id == conversation.id, ChatRequest.status == ChatRequestStatus.PENDING))
            if pending:
                return {"id": conversation.id, "kind": conversation.kind.value, "status": "pending", "request_id": pending.id, "parent_review_pending": pending.parent_review_status == "PENDING", "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}
            if not chat_ready(db, conversation.id, user.id): raise HTTPException(403, "Dieser Chat ist nach den aktuellen Jugendschutzregeln nicht verfügbar.")
            return {"id": conversation.id, "kind": conversation.kind.value, "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}
    conversation = Conversation(kind=ConversationType.PRIVATE, created_by=user.id)
    db.add(conversation); db.flush()
    db.add(ConversationMember(conversation_id=conversation.id, user_id=user.id))
    friends = db.scalar(select(Friendship.id).where(Friendship.user_id == user.id, Friendship.friend_id == user_id)) is not None
    if friends:
        db.add(ConversationMember(conversation_id=conversation.id, user_id=user_id))
        db.commit(); return {"id": conversation.id, "kind": conversation.kind.value, "status": "accepted", "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}
    review_status = "PENDING" if requires_parent_contact_review(user.age_group, target.age_group) else "NOT_REQUIRED"
    request = ChatRequest(conversation_id=conversation.id, sender_id=user.id, receiver_id=user_id, parent_review_status=review_status)
    db.add(request); db.commit(); db.refresh(request)
    return {"id": conversation.id, "kind": conversation.kind.value, "status": "pending", "request_id": request.id, "parent_review_pending": review_status == "PENDING", "parent_supervised": requires_parental_consent(target.age_group), "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if requires_parental_consent(target.age_group) else None}

@router.get("/conversations/requests")
def chat_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(ChatRequest, User).join(User, User.id == ChatRequest.sender_id).where(ChatRequest.receiver_id == user.id, ChatRequest.status == ChatRequestStatus.PENDING).order_by(ChatRequest.created_at.desc())).all()
    return [{"id": request.id, "conversation_id": request.conversation_id, "sender": {"id": sender.id, "username": sender.username, "parent_supervised": requires_parental_consent(sender.age_group)}, "parent_review_pending": request.parent_review_status == "PENDING", "created_at": request.created_at} for request, sender in rows]

@router.post("/conversations/requests/{request_id}/accept")
def accept_chat_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    request = db.get(ChatRequest, request_id)
    if not request or request.receiver_id != user.id or request.status != ChatRequestStatus.PENDING: raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    sender = db.get(User, request.sender_id)
    if not sender or private_contact_forbidden(sender.age_group, user.age_group): raise HTTPException(403, "Diese Chat-Anfrage ist nach den Jugendschutzregeln nicht zulässig.")
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified: raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if request.parent_review_status == "PENDING": raise HTTPException(409, "Diese Anfrage wartet zuerst auf die Elternfreigabe.")
    request.status = ChatRequestStatus.ACCEPTED
    if not member(db, request.conversation_id, user.id): db.add(ConversationMember(conversation_id=request.conversation_id, user_id=user.id))
    db.commit(); return {"status": "accepted", "conversation_id": request.conversation_id}

@router.post("/conversations/requests/{request_id}/reject")
def reject_chat_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    request = db.get(ChatRequest, request_id)
    if not request or request.receiver_id != user.id or request.status != ChatRequestStatus.PENDING: raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
    db.execute(delete(ConversationMember).where(ConversationMember.conversation_id == request.conversation_id))
    db.execute(delete(ChatRequest).where(ChatRequest.id == request.id))
    db.execute(delete(Conversation).where(Conversation.id == request.conversation_id))
    db.commit(); return {"status": "rejected"}

@router.post("/conversations/group")
def create_group(payload: NewGroup, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ids = set(payload.member_ids) | {user.id}; valid = db.scalars(select(User.id).where(User.id.in_(ids), User.is_active.is_(True))).all()
    if len(valid) != len(ids): raise HTTPException(400, "Mindestens ein Gruppenmitglied ist ungültig.")
    members = db.scalars(select(User).where(User.id.in_(ids))).all()
    if requires_parental_consent(user.age_group) and not user.parental_consent_verified: raise HTTPException(403, "Die Elternfreigabe muss zuerst bestätigt werden.")
    if group_requires_moderation([member.age_group for member in members]): raise HTTPException(403, "Diese Gruppe benötigt einen moderierten Bereich und kann hier nicht erstellt werden.")
    conversation = Conversation(kind=ConversationType.GROUP, title=payload.title, created_by=user.id)
    db.add(conversation); db.flush(); db.add_all([ConversationMember(conversation_id=conversation.id, user_id=member_id) for member_id in ids]); db.commit()
    return {"id": conversation.id, "kind": conversation.kind.value, "title": conversation.title}

@router.get("/conversations")
def conversations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Conversation, ConversationMember).join(ConversationMember, ConversationMember.conversation_id == Conversation.id).where(ConversationMember.user_id == user.id).order_by(Conversation.created_at.desc())).all()
    result = []
    for conversation, _ in rows:
        pending = db.scalar(select(ChatRequest.id).where(ChatRequest.conversation_id == conversation.id, ChatRequest.status == ChatRequestStatus.PENDING))
        if pending:
            continue
        title = conversation.title
        recipient = None
        if conversation.kind == ConversationType.PRIVATE:
            recipient = db.scalar(select(User).join(ConversationMember, ConversationMember.user_id == User.id).where(ConversationMember.conversation_id == conversation.id, User.id != user.id))
            title = recipient.username if recipient else "Unbekannter Nutzer"
        supervised = bool(recipient and requires_parental_consent(recipient.age_group))
        result.append({"id": conversation.id, "kind": conversation.kind.value, "title": title, "parent_supervised": supervised, "monitoring_notice": "Dieses Konto steht unter elterlicher Aufsicht. Der verifizierte Elternteil kann Nachrichten lesen, aber nicht senden oder verändern." if supervised else None, "created_at": conversation.created_at})
    return result

@router.get("/conversations/{conversation_id}/messages")
def messages(conversation_id: int, before_id: int | None = Query(default=None), limit: int = Query(default=50, ge=10, le=100), user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Der Chat ist erst nach Bestätigung durch den Empfänger verfügbar.")
    query = select(Message).where(Message.conversation_id == conversation_id)
    if before_id is not None: query = query.where(Message.id < before_id)
    rows = db.scalars(query.order_by(desc(Message.id)).limit(limit)).all()
    rows.reverse()
    return [serialize_message(row, db) for row in rows]

@router.post("/conversations/{conversation_id}/messages")
async def send_message(conversation_id: int, payload: NewMessage, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Der Chat ist erst nach Bestätigung durch den Empfänger verfügbar.")
    message = Message(conversation_id=conversation_id, sender_id=user.id, body=payload.body.strip())
    db.add(message); db.commit(); db.refresh(message); result = serialize_message(message, db)
    await manager.broadcast(conversation_id, {"type": "message", "message": result}); return result

@router.post("/conversations/{conversation_id}/attachments")
async def send_attachment(conversation_id: int, upload: UploadFile = File(...), body: str = Form(default=""), user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not chat_ready(db, conversation_id, user.id): raise HTTPException(403, "Der Chat ist erst nach Bestätigung durch den Empfänger verfügbar.")
    caption = body.strip()
    if len(caption) > 10000: raise HTTPException(422, "Die Nachricht ist zu lang.")
    record = await store_upload(upload, user, db)
    message = Message(conversation_id=conversation_id, sender_id=user.id, body=caption, attachment_file_id=record.id)
    try:
        db.add(message); db.commit(); db.refresh(message)
    except Exception:
        db.rollback()
        db.delete(record)
        db.commit()
        remove_storage_file(record)
        raise
    result = serialize_message(message, db)
    await manager.broadcast(conversation_id, {"type": "message", "message": result}); return result

@router.websocket("/ws/conversations/{conversation_id}")
async def websocket(websocket: WebSocket, conversation_id: int):
    await conversation_websocket(websocket, conversation_id, "v1")


def websocket_user(db: Session, value: str | None) -> User | None:
    """Resolve the current v2 cookie for browser WebSocket handshakes."""
    if not value:
        return None
    if value.startswith("v2."):
        session = db.scalar(select(UserSession).where(UserSession.token_hash == hash_session_token(value[3:]), UserSession.revoked_at.is_(None)))
        if not session or fixed_session_expiry(session.created_at, session.expires_at) <= datetime.now(timezone.utc):
            return None
        return db.get(User, session.user_id)
    user_id = read_session(value)
    return db.get(User, user_id) if user_id else None


def websocket_access_is_current(db: Session, value: str | None, conversation_id: int, user_id: int) -> bool:
    """Re-check session, account status and chat policy during a live connection."""
    user = websocket_user(db, value)
    return bool(user and user.is_active and user.id == user_id and chat_ready(db, conversation_id, user_id))


async def conversation_websocket(websocket: WebSocket, conversation_id: int, version: str) -> None:
    if not websocket_origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    value = websocket.cookies.get("crafthub_session")
    with SessionLocal() as db:
        user = websocket_user(db, value)
        user_id = user.id if user else None
        if not user or not user.is_active or not chat_ready(db, conversation_id, user.id): await websocket.close(code=4403); return
    await manager.connect(conversation_id, websocket)
    try:
        if version == "v2":
            hello = await websocket.receive_json()
            if hello.get("type") != "hello":
                await websocket.send_json({"type": "error", "message": "WebSocket-v2-Handshake fehlt."})
                await websocket.close(code=1002)
                return
            await websocket.send_json({"type": "ready", "version": version, "conversation_id": conversation_id})
        while True:
            try:
                data = await websocket.receive_json()
            except ValueError:
                await websocket.send_json({"type": "error", "message": "Ungültiges WebSocket-JSON."})
                continue
            with SessionLocal() as db:
                if not websocket_access_is_current(db, value, conversation_id, user_id):
                    await websocket.close(code=4401)
                    return
            message_type = data.get("type")
            if message_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if message_type == "typing":
                await manager.broadcast(conversation_id, {"type": "typing", "user_id": user_id, "active": bool(data.get("active"))})
                continue
            if message_type != "message":
                await websocket.send_json({"type": "error", "message": "Unbekannter WebSocket-Nachrichtentyp."})
                continue
            body = str(data.get("body", "")).strip()
            if not body or len(body) > 10000: await websocket.send_json({"type": "error", "message": "Ungültige Nachricht."}); continue
            with SessionLocal() as db:
                message = Message(conversation_id=conversation_id, sender_id=user_id, body=body); db.add(message); db.commit(); db.refresh(message)
                payload = {"type": "message", "message": serialize_message(message, db)}
            await manager.broadcast(conversation_id, payload)
    except WebSocketDisconnect: manager.disconnect(conversation_id, websocket)
    except Exception:
        manager.disconnect(conversation_id, websocket)
        if websocket.client_state.name == "CONNECTED":
            await websocket.close(code=1011)


@v2_router.websocket("/ws/conversations/{conversation_id}")
async def websocket_v2(websocket: WebSocket, conversation_id: int):
    """Versioned real-time chat transport; v1 remains available for clients in the field."""
    await conversation_websocket(websocket, conversation_id, "v2")
