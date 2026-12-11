"""Runtime-worker authentication and lease authorization."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.security import hash_session_token
from backend.app.core.config import get_settings
from backend.app.core.audit import add_audit_log
from backend.app.developer.center_models import RuntimeWorker, RuntimeWorkspaceLease, utcnow
from backend.app.runtime.capabilities import get_runtime_capability


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def worker_secret() -> str:
    secret = (get_settings().workspace_runtime_worker_secret or "").strip()
    if len(secret) < 32:
        raise HTTPException(503, "Runtime-Worker ist nicht sicher konfiguriert.")
    return secret


def handshake_signature(worker_id: str, provider: str, nonce: str, timestamp: int, secret: str) -> str:
    message = f"{worker_id}|{provider}|{nonce}|{timestamp}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def configured_provider(provider: str) -> None:
    configured = get_settings().workspace_runtime_provider.strip().lower()
    if configured in {"", "disabled", "none", "off"} or provider.lower() != configured:
        raise HTTPException(503, "Dieser Runtime-Provider ist nicht freigeschaltet.")


def issue_handshake_challenge(worker_id: str, provider: str, db: Session) -> dict:
    worker_secret()
    configured_provider(provider)
    now = datetime.now(timezone.utc)
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == worker_id))
    if worker and worker.revoked_at is not None:
        raise HTTPException(403, "Dieser Runtime-Worker wurde widerrufen.")
    if not worker:
        worker = RuntimeWorker(worker_id=worker_id, provider=provider)
        db.add(worker)
    elif worker.provider != provider:
        raise HTTPException(409, "Worker-ID ist bereits an einen anderen Provider gebunden.")
    nonce = secrets.token_urlsafe(32)
    worker.challenge_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    worker.challenge_created_at = now
    worker.challenge_expires_at = now + timedelta(seconds=get_settings().workspace_runtime_handshake_ttl_seconds)
    worker.session_token_hash = None
    worker.session_expires_at = None
    db.commit()
    return {"worker_id": worker.worker_id, "provider": worker.provider, "nonce": nonce, "timestamp": int(now.timestamp()), "expires_at": worker.challenge_expires_at}


def verify_handshake(worker_id: str, provider: str, nonce: str, timestamp: int, signature: str, db: Session) -> dict:
    secret = worker_secret()
    configured_provider(provider)
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == worker_id, RuntimeWorker.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    if not worker or worker.provider != provider or not worker.challenge_hash or not worker.challenge_expires_at:
        raise HTTPException(401, "Runtime-Handshake ist ungültig.")
    if aware(worker.challenge_expires_at) <= now or not hmac.compare_digest(worker.challenge_hash, hashlib.sha256(nonce.encode("utf-8")).hexdigest()):
        raise HTTPException(401, "Runtime-Challenge ist ungültig oder abgelaufen.")
    if abs(int(now.timestamp()) - timestamp) > get_settings().workspace_runtime_request_skew_seconds:
        raise HTTPException(401, "Runtime-Handshake liegt außerhalb des erlaubten Zeitfensters.")
    expected = handshake_signature(worker_id, provider, nonce, timestamp, secret)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Runtime-Signatur ist ungültig.")
    session_token = secrets.token_urlsafe(48)
    worker.challenge_hash = None
    worker.challenge_created_at = None
    worker.challenge_expires_at = None
    worker.session_token_hash = hash_session_token(session_token)
    worker.session_expires_at = now + timedelta(seconds=get_settings().workspace_runtime_session_ttl_seconds)
    worker.verified_at = now
    worker.last_seen_at = now
    db.commit()
    return {"worker_id": worker.worker_id, "provider": worker.provider, "session_token": session_token, "expires_at": worker.session_expires_at}


def require_runtime_callback(request: Request, db: Session) -> RuntimeWorker:
    worker_id = request.headers.get("x-crafthub-runtime-worker", "")
    session_token = request.headers.get("x-crafthub-runtime-session", "")
    if not worker_id or not session_token:
        raise HTTPException(401, "Runtime-Session fehlt.")
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == worker_id, RuntimeWorker.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    if not worker or not worker.session_token_hash or not hmac.compare_digest(worker.session_token_hash, hash_session_token(session_token)):
        raise HTTPException(401, "Runtime-Authentifizierung fehlgeschlagen.")
    if not worker.session_expires_at or aware(worker.session_expires_at) <= now:
        raise HTTPException(401, "Runtime-Session ist abgelaufen.")
    configured_provider(worker.provider)
    worker.last_seen_at = now
    return worker


def require_runtime_ready(worker: RuntimeWorker) -> None:
    capability = get_runtime_capability(get_settings(), worker_verified=True)
    if not capability.ready:
        raise HTTPException(503, f"Runtime ist noch nicht sicher bereit: {capability.reason}")


def require_workspace_lease(workspace_id: int, worker: RuntimeWorker, token: str, db: Session) -> RuntimeWorkspaceLease:
    lease = db.scalar(select(RuntimeWorkspaceLease).where(
        RuntimeWorkspaceLease.workspace_id == workspace_id,
        RuntimeWorkspaceLease.runtime_worker_id == worker.id,
        RuntimeWorkspaceLease.lease_token_hash == hash_session_token(token),
        RuntimeWorkspaceLease.released_at.is_(None),
    ))
    if not lease or aware(lease.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Workspace-Lease ist ungültig oder abgelaufen.")
    return lease


def _serialize_worker(worker: RuntimeWorker, now: datetime) -> dict:
    session_active = bool(worker.session_expires_at and worker.revoked_at is None and aware(worker.session_expires_at) > now)
    return {
        "id": worker.id,
        "worker_id": worker.worker_id,
        "provider": worker.provider,
        "status": "REVOKED" if worker.revoked_at is not None else ("ACTIVE" if session_active else "INACTIVE"),
        "session_active": session_active,
        "verified_at": worker.verified_at,
        "last_seen_at": worker.last_seen_at,
        "session_expires_at": worker.session_expires_at,
        "revoked_at": worker.revoked_at,
        "created_at": worker.created_at,
        "updated_at": worker.updated_at,
    }


def list_runtime_workers(db: Session) -> list[dict]:
    now = datetime.now(timezone.utc)
    workers = db.scalars(select(RuntimeWorker).order_by(RuntimeWorker.created_at.desc())).all()
    return [_serialize_worker(worker, now) for worker in workers]


def set_worker_revocation(worker_id: str, *, revoked: bool, actor_id: int, db: Session) -> dict:
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == worker_id))
    if not worker:
        raise HTTPException(404, "Runtime-Worker nicht gefunden.")
    now = utcnow()
    if revoked:
        if worker.revoked_at is None:
            worker.revoked_at = now
        worker.challenge_hash = None
        worker.challenge_created_at = None
        worker.challenge_expires_at = None
        worker.session_token_hash = None
        worker.session_expires_at = None
        for lease in db.scalars(select(RuntimeWorkspaceLease).where(
            RuntimeWorkspaceLease.runtime_worker_id == worker.id,
            RuntimeWorkspaceLease.released_at.is_(None),
        )).all():
            lease.released_at = now
        action = "RUNTIME_WORKER_REVOKED"
    else:
        if worker.revoked_at is None:
            return _serialize_worker(worker, now)
        worker.revoked_at = None
        worker.challenge_hash = None
        worker.challenge_created_at = None
        worker.challenge_expires_at = None
        worker.session_token_hash = None
        worker.session_expires_at = None
        action = "RUNTIME_WORKER_RESTORED"
    add_audit_log(db, actor_id=actor_id, action=action, target_type="RuntimeWorker", target_id=worker.id, details={"worker_id": worker.worker_id, "provider": worker.provider})
    db.commit()
    db.refresh(worker)
    return _serialize_worker(worker, now)
