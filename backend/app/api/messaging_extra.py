from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.messaging import manager
from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.messaging.service import (
    add_member as add_member_service,
    add_reaction as add_reaction_service,
    chat_ready,
    delete_message as delete_message_service,
    edit_message as edit_message_service,
    list_members as list_members_service,
    pin_message as pin_message_service,
    remove_member as remove_member_service,
    remove_reaction as remove_reaction_service,
    unpin_message as unpin_message_service,
)


router = APIRouter(prefix="/api/v1", tags=["messaging-controls"])


class MessageEdit(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class Reaction(BaseModel):
    emoji: str = Field(min_length=1, max_length=32)


@router.get("/conversations/{conversation_id}/members")
def get_members(conversation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not chat_ready(db, conversation_id, user.id):
        raise HTTPException(403, "Kein Zugriff.")
    return list_members_service(db, conversation_id=conversation_id)


@router.post("/conversations/{conversation_id}/members/{user_id}")
def create_member(conversation_id: int, user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return add_member_service(db, conversation_id=conversation_id, target_id=user_id, user=user)


@router.delete("/conversations/{conversation_id}/members/{user_id}")
def delete_member(conversation_id: int, user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return remove_member_service(db, conversation_id=conversation_id, target_id=user_id, user=user)


@router.patch("/conversations/{conversation_id}/messages/{message_id}")
async def edit_message(conversation_id: int, message_id: int, payload: MessageEdit, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = edit_message_service(db, conversation_id=conversation_id, message_id=message_id, body=payload.body, user=user)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return result


@router.delete("/conversations/{conversation_id}/messages/{message_id}")
async def delete_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = delete_message_service(db, conversation_id=conversation_id, message_id=message_id, user=user)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result["message"]})
    return result


@router.post("/conversations/{conversation_id}/messages/{message_id}/reactions")
async def add_reaction(conversation_id: int, message_id: int, payload: Reaction, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = add_reaction_service(db, conversation_id=conversation_id, message_id=message_id, emoji=payload.emoji, user=user)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result})
    return result


@router.delete("/conversations/{conversation_id}/messages/{message_id}/reactions/{emoji}")
async def remove_reaction(conversation_id: int, message_id: int, emoji: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = remove_reaction_service(db, conversation_id=conversation_id, message_id=message_id, emoji=emoji, user=user)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result["message"]})
    return result


@router.post("/conversations/{conversation_id}/messages/{message_id}/pin")
async def pin_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = pin_message_service(db, conversation_id=conversation_id, message_id=message_id, user=user)
    await manager.broadcast(conversation_id, {"type": "message_updated", "message": result["message"]})
    return result


@router.delete("/conversations/{conversation_id}/messages/{message_id}/pin")
async def unpin_message(conversation_id: int, message_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    result = unpin_message_service(db, conversation_id=conversation_id, message_id=message_id, user=user)
    if result.get("message"):
        await manager.broadcast(conversation_id, {"type": "message_updated", "message": result["message"]})
    return result
