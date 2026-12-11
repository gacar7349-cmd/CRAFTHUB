from pathlib import Path
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import admin_user, current_user
from backend.app.auth.models import User
from backend.app.core.database import get_db
from backend.app.files.service import remove_storage_file, storage_path, store_upload
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ConversationMember, Message

router = APIRouter(prefix="/api/v1/files", tags=["files"])

@router.get("")
def list_files(user: User = Depends(current_user), db: Session = Depends(get_db)):
    attached_file_ids = select(Message.attachment_file_id).where(Message.attachment_file_id.is_not(None))
    query = select(StoredFile).where(StoredFile.owner_id == user.id, ~StoredFile.id.in_(attached_file_ids)).order_by(StoredFile.created_at.desc())
    rows = db.scalars(query).all()
    return [{"id": row.id, "name": row.original_name, "size": row.size, "content_type": row.content_type, "sha256": row.sha256, "owner_id": row.owner_id, "created_at": row.created_at} for row in rows]

@router.post("", status_code=201)
async def upload_file(upload: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    record = await store_upload(upload, user, db)
    return {"id": record.id, "name": record.original_name, "size": record.size, "sha256": record.sha256}

@router.get("/{file_id}/download")
def download_file(file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    record = db.get(StoredFile, file_id)
    if not record: raise HTTPException(404, "Datei nicht gefunden.")
    shared_in_chat = db.scalar(select(Message.id).join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id).where(Message.attachment_file_id == file_id, ConversationMember.user_id == user.id)) is not None
    if record.owner_id != user.id and not shared_in_chat: raise HTTPException(403, "Kein Zugriff auf diese private Datei.")
    path = storage_path() / record.storage_name
    if not path.is_file(): raise HTTPException(410, "Datei ist nicht mehr verfügbar.")
    return FileResponse(path, filename=record.original_name, media_type=record.content_type)

@router.delete("/{file_id}")
def delete_file(file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    record = db.get(StoredFile, file_id)
    if not record: raise HTTPException(404, "Datei nicht gefunden.")
    if record.owner_id != user.id and user.role not in {"OWNER", "ADMIN"}: raise HTTPException(403, "Kein Zugriff auf diese Datei.")
    if db.scalar(select(Message.id).where(Message.attachment_file_id == file_id)) is not None: raise HTTPException(409, "Diese Datei ist noch an eine Chatnachricht angehängt.")
    db.delete(record)
    db.commit()
    remove_storage_file(record)
    return {"status": "deleted_permanently", "file_id": file_id}
