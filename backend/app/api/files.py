import hashlib
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from backend.app.auth.dependencies import admin_user, current_user
from backend.app.auth.models import User
from backend.app.core.config import get_settings
from backend.app.db import get_db
from backend.app.files.models import StoredFile
from backend.app.messaging.models import ConversationMember, Message

router = APIRouter(prefix="/api/v1/files", tags=["files"])
ALLOWED_EXTENSIONS = {".jar", ".zip", ".rar", ".java", ".json", ".yaml", ".yml", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp", ".pdf"}
MAX_FILE_SIZE = 5 * 1024 * 1024 * 1024
MAX_TOTAL_STORAGE = 5 * 1024 * 1024 * 1024

def storage_path() -> Path:
    path = Path(get_settings().storage_dir).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path

def safe_name(name: str) -> str:
    return Path(name).name[:255]

async def store_upload(upload: UploadFile, user: User, db: Session) -> StoredFile:
    original_name = safe_name(upload.filename or "upload.bin")
    if Path(original_name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, "Dieser Dateityp ist nicht freigegeben.")
    used_storage = db.scalar(select(func.coalesce(func.sum(StoredFile.size), 0)).where(StoredFile.owner_id == user.id)) or 0
    if used_storage >= MAX_TOTAL_STORAGE:
        raise HTTPException(413, "Dein persönlicher Speicher von 5 GB ist vollständig belegt.")
    remaining_storage = MAX_TOTAL_STORAGE - used_storage
    storage_name = uuid.uuid4().hex + Path(original_name).suffix.lower()
    destination = storage_path() / storage_name
    digest = hashlib.sha256()
    size = 0
    try:
        with destination.open("wb") as target:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(413, "Datei ist größer als 5 GB.")
                if size > remaining_storage:
                    raise HTTPException(413, "Dein persönlicher Speicher von 5 GB reicht für diese Datei nicht aus.")
                digest.update(chunk)
                target.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    record = StoredFile(original_name=original_name, storage_name=storage_name, content_type=upload.content_type or "application/octet-stream", size=size, sha256=digest.hexdigest(), owner_id=user.id)
    db.add(record); db.commit(); db.refresh(record)
    return record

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
    (storage_path() / record.storage_name).unlink(missing_ok=True)
    db.delete(record); db.commit()
    return {"status": "deleted_permanently", "file_id": file_id}
