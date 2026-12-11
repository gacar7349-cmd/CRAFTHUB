"""Private file-storage operations shared by HTTP and messaging flows."""

import hashlib
import logging
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth.models import User
from backend.app.core.config import get_settings
from backend.app.files.models import StoredFile


logger = logging.getLogger("crafthub.files")

ALLOWED_EXTENSIONS = {
    ".jar", ".zip", ".rar", ".java", ".json", ".yaml", ".yml", ".txt", ".md",
    ".png", ".jpg", ".jpeg", ".webp", ".pdf",
}
MAX_FILE_SIZE = 5 * 1024 * 1024 * 1024
MAX_TOTAL_STORAGE = 5 * 1024 * 1024 * 1024
BINARY_SIGNATURES = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".pdf": (b"%PDF-",),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".jar": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".rar": (b"Rar!\x1a\x07",),
}


def storage_path() -> Path:
    path = Path(get_settings().storage_dir).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_name(name: str) -> str:
    return Path(name).name[:255]


def remove_storage_file(record: StoredFile) -> None:
    """Remove a file after its database reference was committed."""

    try:
        (storage_path() / record.storage_name).unlink(missing_ok=True)
    except OSError:
        logger.exception("Physische Datei konnte nicht entfernt werden", extra={"file_id": record.id})


async def store_upload(upload: UploadFile, user: User, db: Session) -> StoredFile:
    original_name = safe_name(upload.filename or "upload.bin")
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, "Dieser Dateityp ist nicht freigegeben.")

    # Lock the owner row on PostgreSQL so concurrent uploads cannot bypass the quota.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    used_storage = db.scalar(select(func.coalesce(func.sum(StoredFile.size), 0)).where(StoredFile.owner_id == user.id)) or 0
    if used_storage >= MAX_TOTAL_STORAGE:
        raise HTTPException(413, "Dein persönlicher Speicher von 5 GB ist vollständig belegt.")
    remaining_storage = MAX_TOTAL_STORAGE - used_storage
    storage_name = uuid.uuid4().hex + Path(original_name).suffix.lower()
    destination = storage_path() / storage_name
    digest = hashlib.sha256()
    size = 0
    first_chunk = True
    try:
        with destination.open("wb") as target:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(413, "Datei ist größer als 5 GB.")
                if size > remaining_storage:
                    raise HTTPException(413, "Dein persönlicher Speicher von 5 GB reicht für diese Datei nicht aus.")
                if first_chunk:
                    signatures = BINARY_SIGNATURES.get(extension)
                    if signatures and not any(chunk.startswith(signature) for signature in signatures):
                        raise HTTPException(415, "Der Dateiinhalt passt nicht zur Dateiendung.")
                    if not signatures and b"\x00" in chunk[:4096]:
                        raise HTTPException(415, "Binärdateien sind für diese Dateiendung nicht zulässig.")
                    first_chunk = False
                digest.update(chunk)
                target.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    record = StoredFile(
        original_name=original_name,
        storage_name=storage_name,
        content_type=upload.content_type or "application/octet-stream",
        size=size,
        sha256=digest.hexdigest(),
        owner_id=user.id,
    )
    try:
        db.add(record)
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise
    return record
