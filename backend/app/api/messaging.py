from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, desc, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.auth.security import read_session
from backend.app.api.files import store_upload
from backend.app.db import SessionLocal, get_db
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ChatRequest, ChatRequestStatus, Conversation, ConversationMember, ConversationType, Message, MessageReaction, PinnedMessage
from backend.app.social.models import Friendship

router = APIRouter(prefix="/api/v1", tags=["messaging"])

class NewMessage(BaseModel):
    body: str = Field(min_length=1, max_length=10000)

class NewGroup(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    member_ids: list[int] = Field(default_factory=list)

class ConnectionManager:
    def __init__(self): self.connections: dict[int, set[WebSocket]] = {}
    async def connect(self, conversation_id: int, websocket: WebSocket):
        await websocket.accept(); self.connections.setdefault(conversation_id, set()).add(websocket)
    def disconnect(self, conversation_id: int, websocket: WebSocket): self.connections.get(conversation_id, set()).discard(websocket)
    async def broadcast(self, conversation_id: int, payload: dict):
        dead = []
        for websocket in self.connections.get(conversation_id, set()):
            try: await websocket.send_json(payload)
            except Exception: dead.append(websocket)
        for websocket in dead: self.disconnect(conversation_id, websocket)

manager = ConnectionManager()

def member(db: Session, conversation_id: int, user_id: int) -> bool:
    return db.scalar(select(ConversationMember.id).where(and_(ConversationMember.conversation_id == conversation_id, ConversationMember.user_id == user_id))) is not None

def chat_ready(db: Session, conversation_id: int, user_id: int) -> bool:
    return member(db, conversation_id, user_id) and db.scalar(select(ChatRequest.id).where(ChatRequest.conversation_id == conversation_id, ChatRequest.status == ChatRequestStatus.PENDING)) is None

def serialize_message(message: Message, db: Session) -> dict:
    sender = db.get(User, message.sender_id)
    reactions = db.scalars(select(MessageReaction).where(MessageReaction.message_id == message.id)).all()
    attachment = db.get(StoredFile, message.attachment_file_id) if message.attachment_file_id else None
    return {"id": message.id, "conversation_id": message.conversation_id, "sender_id": message.sender_id, "sender_username": sender.username if sender else "unknown", "body": "[Nachricht gelöscht]" if message.deleted_at else message.body, "created_at": message.created_at, "edited_at": message.edited_at, "reactions": [{"emoji": item.emoji, "user_id": item.user_id} for item in reactions], "pinned": db.scalar(select(PinnedMessage.id).where(PinnedMessage.message_id == message.id)) is not None, "attachment": {"id": attachment.id, "name": attachment.original_name, "size": attachment.size, "content_type": attachment.content_type} if attachment else None}

@router.post("/conversations/private/{user_id}")
def private_conversation(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user_id == user.id or not db.get(User, user_id): raise HTTPException(404, "Zielnutzer nicht gefunden.")
    query = select(Conversation).join(ConversationMember, ConversationMember.conversation_id == Conversation.id).where(Conversation.kind == ConversationType.PRIVATE, ConversationMember.user_id == user.id)
    for conversation in db.scalars(query).all():
        if member(db, conversation.id, user_id): return {"id": conversation.id, "kind": conversation.kind.value}
    conversation = Conversation(kind=ConversationType.PRIVATE, created_by=user.id)
    db.add(conversation); db.flush()
    db.add(ConversationMember(conversation_id=conversation.id, user_id=user.id))
    friends = db.scalar(select(Friendship.id).where(Friendship.user_id == user.id, Friendship.friend_id == user_id)) is not None
    if friends:
        db.add(ConversationMember(conversation_id=conversation.id, user_id=user_id))
        db.commit(); return {"id": conversation.id, "kind": conversation.kind.value, "status": "accepted"}
    existing_request = db.scalar(select(ChatRequest).where(ChatRequest.sender_id == user.id, ChatRequest.receiver_id == user_id, ChatRequest.status == ChatRequestStatus.PENDING))
    if existing_request:
        db.rollback(); return {"status": "pending", "request_id": existing_request.id}
    request = ChatRequest(conversation_id=conversation.id, sender_id=user.id, receiver_id=user_id)
    db.add(request); db.commit(); db.refresh(request)
    return {"id": conversation.id, "kind": conversation.kind.value, "status": "pending", "request_id": request.id}

@router.get("/conversations/requests")
def chat_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(ChatRequest, User).join(User, User.id == ChatRequest.sender_id).where(ChatRequest.receiver_id == user.id, ChatRequest.status == ChatRequestStatus.PENDING).order_by(ChatRequest.created_at.desc())).all()
    return [{"id": request.id, "conversation_id": request.conversation_id, "sender": {"id": sender.id, "username": sender.username, "email": sender.email}, "created_at": request.created_at} for request, sender in rows]

@router.post("/conversations/requests/{request_id}/accept")
def accept_chat_request(request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    request = db.get(ChatRequest, request_id)
    if not request or request.receiver_id != user.id or request.status != ChatRequestStatus.PENDING: raise HTTPException(404, "Chat-Anfrage nicht gefunden.")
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
    conversation = Conversation(kind=ConversationType.GROUP, title=payload.title, created_by=user.id)
    db.add(conversation); db.flush(); db.add_all([ConversationMember(conversation_id=conversation.id, user_id=member_id) for member_id in ids]); db.commit()
    return {"id": conversation.id, "kind": conversation.kind.value, "title": conversation.title}

@router.get("/conversations")
def conversations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Conversation, ConversationMember).join(ConversationMember, ConversationMember.conversation_id == Conversation.id).where(ConversationMember.user_id == user.id).order_by(Conversation.created_at.desc())).all()
    result = []
    for conversation, _ in rows:
        title = conversation.title
        if conversation.kind == ConversationType.PRIVATE:
            recipient = db.scalar(select(User).join(ConversationMember, ConversationMember.user_id == User.id).where(ConversationMember.conversation_id == conversation.id, User.id != user.id))
            title = recipient.username if recipient else "Unbekannter Nutzer"
        result.append({"id": conversation.id, "kind": conversation.kind.value, "title": title, "created_at": conversation.created_at})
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
    db.add(message); db.commit(); db.refresh(message); result = serialize_message(message, db)
    await manager.broadcast(conversation_id, {"type": "message", "message": result}); return result

@router.websocket("/ws/conversations/{conversation_id}")
async def websocket(websocket: WebSocket, conversation_id: int):
    value = websocket.cookies.get("crafthub_session"); user_id = read_session(value) if value else None
    with SessionLocal() as db:
        user = db.get(User, user_id) if user_id else None
        if not user or not user.is_active or not chat_ready(db, conversation_id, user.id): await websocket.close(code=4403); return
    await manager.connect(conversation_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            if data.get("type") != "message": continue
            body = str(data.get("body", "")).strip()
            if not body or len(body) > 10000: await websocket.send_json({"type": "error", "message": "Ungültige Nachricht."}); continue
            with SessionLocal() as db:
                message = Message(conversation_id=conversation_id, sender_id=user_id, body=body); db.add(message); db.commit(); db.refresh(message)
                payload = {"type": "message", "message": serialize_message(message, db)}
            await manager.broadcast(conversation_id, payload)
    except WebSocketDisconnect: manager.disconnect(conversation_id, websocket)
    except Exception:
        manager.disconnect(conversation_id, websocket); await websocket.close(code=1011)
