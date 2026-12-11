import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import AuditLog, Role, User, UserSession
from backend.app.auth.permissions import has_permission
from backend.app.auth.security import fixed_session_expiry, hash_session_token, new_session_token
from backend.app.core.config import get_settings
from backend.app.db import get_db
from backend.app.developer.center_models import DeveloperTask, RuntimeWorker, RuntimeWorkspaceLease, Workspace, WorkspaceAccessGrant, WorkspaceProfile, WorkspaceStatus, utcnow
from backend.app.projects.models import Project, ProjectMember, ProjectRole
from backend.app.runtime.capabilities import get_runtime_capability

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])
gateway_router = APIRouter(tags=["workspace-gateway"])
ACCESS_TOKEN_TTL = timedelta(minutes=10)
GATEWAY_COOKIE_PREFIX = "crafthub_gateway_"
HOP_BY_HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "cookie", "authorization"}


class ResourcePolicy(BaseModel):
    cpu_cores: int = Field(default=2, ge=1, le=16)
    memory_mb: int = Field(default=2048, ge=256, le=32768)
    storage_mb: int = Field(default=4096, ge=512, le=102400)
    max_runtime_minutes: int = Field(default=1440, ge=30, le=43200)
    max_processes: int = Field(default=128, ge=1, le=256)


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    profile: WorkspaceProfile = WorkspaceProfile.FULL_STACK
    project_id: int | None = None
    task_id: int | None = None
    resource_policy: ResourcePolicy = ResourcePolicy()


class WorkspaceTransition(BaseModel):
    status: WorkspaceStatus
    failure_reason: str | None = Field(default=None, max_length=2000)


class GatewayTokenRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)


class RuntimeUpdate(BaseModel):
    provider: str = Field(min_length=3, max_length=48)
    status: WorkspaceStatus
    lease_token: str = Field(min_length=32, max_length=256)
    workspace_url: str | None = Field(default=None, min_length=8, max_length=512, pattern=r"^https?://")
    failure_reason: str | None = Field(default=None, max_length=2000)


class RuntimeHeartbeat(BaseModel):
    provider: str = Field(min_length=3, max_length=48)
    lease_token: str = Field(min_length=32, max_length=256)
    workspace_url: str | None = Field(default=None, min_length=8, max_length=512, pattern=r"^https?://")


class RuntimeReconcileRequest(BaseModel):
    idle_after_minutes: int = Field(default=30, ge=5, le=10080)


class RuntimeQueueClaim(BaseModel):
    max_items: int = Field(default=1, ge=1, le=20)
    lease_seconds: int = Field(default=900, ge=60, le=3600)


class RuntimeHandshakeChallenge(BaseModel):
    worker_id: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    provider: str = Field(min_length=3, max_length=48, pattern=r"^[A-Za-z0-9._:-]+$")


class RuntimeHandshakeVerify(BaseModel):
    worker_id: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    provider: str = Field(min_length=3, max_length=48, pattern=r"^[A-Za-z0-9._:-]+$")
    nonce: str = Field(min_length=32, max_length=256)
    timestamp: int = Field(ge=1)
    signature: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")


VALID_TRANSITIONS: dict[WorkspaceStatus, set[WorkspaceStatus]] = {
    WorkspaceStatus.REQUESTED: {WorkspaceStatus.QUEUED, WorkspaceStatus.DELETING},
    WorkspaceStatus.QUEUED: {WorkspaceStatus.PROVISIONING, WorkspaceStatus.STOPPING, WorkspaceStatus.FAILED},
    WorkspaceStatus.PROVISIONING: {WorkspaceStatus.STARTING, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED},
    WorkspaceStatus.STARTING: {WorkspaceStatus.RUNNING, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED},
    WorkspaceStatus.RUNNING: {WorkspaceStatus.IDLE, WorkspaceStatus.SUSPENDING, WorkspaceStatus.STOPPING, WorkspaceStatus.QUARANTINED},
    WorkspaceStatus.IDLE: {WorkspaceStatus.RUNNING, WorkspaceStatus.SUSPENDING, WorkspaceStatus.STOPPING},
    WorkspaceStatus.SUSPENDING: {WorkspaceStatus.SUSPENDED, WorkspaceStatus.FAILED},
    WorkspaceStatus.SUSPENDED: {WorkspaceStatus.STARTING, WorkspaceStatus.STOPPING, WorkspaceStatus.DELETING},
    WorkspaceStatus.STOPPING: {WorkspaceStatus.STOPPED, WorkspaceStatus.FAILED},
    WorkspaceStatus.STOPPED: {WorkspaceStatus.QUEUED, WorkspaceStatus.DELETING},
    WorkspaceStatus.FAILED: {WorkspaceStatus.QUEUED, WorkspaceStatus.STOPPED, WorkspaceStatus.QUARANTINED},
    WorkspaceStatus.QUARANTINED: {WorkspaceStatus.STOPPED, WorkspaceStatus.DELETING},
    WorkspaceStatus.DELETING: {WorkspaceStatus.DELETED, WorkspaceStatus.FAILED},
    WorkspaceStatus.DELETED: set(),
}


def workspace_manager(db: Session, user: User) -> bool:
    return user.role == Role.OWNER.value or has_permission(db, user, "CAN_MANAGE_WORKSPACES")


def can_access(db: Session, workspace: Workspace, user: User) -> bool:
    return workspace.owner_id == user.id or workspace_manager(db, user)


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def validate_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin and origin not in get_settings().cors_origins:
        raise HTTPException(403, "Origin ist für das Workspace-Gateway nicht freigegeben.")
    return origin


def gateway_path(workspace_id: int) -> str:
    return f"/workspace-gateway/{workspace_id}"


def validate_runtime_url(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlparse(value)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    settings = get_settings()
    allowed_hosts = {item.strip().lower() for item in settings.workspace_runtime_allowed_hosts.split(",") if item.strip()}
    query_items = parse_qsl(parsed.query, keep_blank_values=False)
    valid_token_query = len(query_items) == 1 and query_items[0][0] == "tkn" and bool(re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", query_items[0][1]))
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password or (parsed.query and not valid_token_query) or parsed.fragment:
        raise HTTPException(422, "Runtime-Adresse ist für das Gateway nicht zulässig.")
    if hostname in {"localhost", "localhost.localdomain", "0.0.0.0", "::1"}:
        raise HTTPException(422, "Runtime-Adresse darf nicht auf den lokalen Host zeigen.")
    if hostname in allowed_hosts:
        return value
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        if "." in hostname or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", hostname):
            raise HTTPException(422, "Runtime-Hostname muss ein interner Worker-Hostname sein.")
    else:
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise HTTPException(422, "Runtime-IP ist für das Gateway nicht zulässig.")
    return value


def gateway_cookie_name(workspace_id: int) -> str:
    return f"{GATEWAY_COOKIE_PREFIX}{workspace_id}"


def _runtime_worker_secret() -> str:
    secret = (get_settings().workspace_runtime_worker_secret or "").strip()
    if len(secret) < 32:
        raise HTTPException(503, "Runtime-Worker ist nicht sicher konfiguriert.")
    return secret


def _runtime_signature(worker_id: str, provider: str, nonce: str, timestamp: int, secret: str) -> str:
    message = f"{worker_id}|{provider}|{nonce}|{timestamp}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _configured_provider(provider: str) -> None:
    settings = get_settings()
    configured = settings.workspace_runtime_provider.strip().lower()
    if configured in {"", "disabled", "none", "off"} or provider.lower() != configured:
        raise HTTPException(503, "Dieser Runtime-Provider ist nicht freigeschaltet.")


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
    _configured_provider(worker.provider)
    worker.last_seen_at = now
    return worker


def require_runtime_ready(db: Session, worker: RuntimeWorker) -> None:
    settings = get_settings()
    capability = get_runtime_capability(settings, worker_verified=True)
    if not capability.ready:
        raise HTTPException(503, f"Runtime ist noch nicht sicher bereit: {capability.reason}")


def require_workspace_lease(db: Session, workspace_id: int, worker: RuntimeWorker, token: str) -> RuntimeWorkspaceLease:
    lease = db.scalar(select(RuntimeWorkspaceLease).where(
        RuntimeWorkspaceLease.workspace_id == workspace_id,
        RuntimeWorkspaceLease.runtime_worker_id == worker.id,
        RuntimeWorkspaceLease.lease_token_hash == hash_session_token(token),
        RuntimeWorkspaceLease.released_at.is_(None),
    ))
    if not lease or aware(lease.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Workspace-Lease ist ungültig oder abgelaufen.")
    return lease


def active_v2_session(request: Request, user: User, db: Session) -> UserSession:
    value = request.cookies.get("crafthub_session", "")
    if not value.startswith("v2."):
        raise HTTPException(403, "Für Workspace-Zugriff ist eine aktuelle Session erforderlich. Bitte neu anmelden.")
    session = db.scalar(select(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash == hash_session_token(value[3:]), UserSession.revoked_at.is_(None)))
    effective_expiry = fixed_session_expiry(session.created_at, session.expires_at) if session else None
    if not session or not effective_expiry or effective_expiry <= datetime.now(timezone.utc):
        raise HTTPException(401, "Die CraftHub-Session ist abgelaufen.")
    if effective_expiry < aware(session.expires_at):
        session.expires_at = effective_expiry
    return session


def create_gateway_grant(workspace_id: int, request: Request, user: User, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, str]:
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if not can_access(db, workspace, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Workspace.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE}:
        raise HTTPException(409, "Der Workspace ist derzeit nicht erreichbar.")
    if not workspace.workspace_url:
        raise HTTPException(503, "Der Runtime-Provider hat noch keine interne Gateway-Adresse bereitgestellt.")
    settings = get_settings()
    if not settings.workspace_runtime_gateway_origin or not settings.workspace_runtime_gateway_ready:
        raise HTTPException(503, "Workspace-Gateway ist noch nicht betriebsbereit.")
    origin = validate_origin(request)
    session = active_v2_session(request, user, db)
    now = datetime.now(timezone.utc)
    for existing in db.scalars(select(WorkspaceAccessGrant).where(
        WorkspaceAccessGrant.workspace_id == workspace.id,
        WorkspaceAccessGrant.user_id == user.id,
        WorkspaceAccessGrant.session_id == session.id,
        WorkspaceAccessGrant.revoked_at.is_(None),
    )).all():
        existing.revoked_at = now
    raw_token = new_session_token()
    grant = WorkspaceAccessGrant(
        workspace_id=workspace.id,
        user_id=user.id,
        session_id=session.id,
        token_hash=hash_session_token(raw_token),
        origin=origin,
        created_at=now,
        expires_at=now + ACCESS_TOKEN_TTL,
    )
    db.add(grant)
    db.flush()
    db.add(AuditLog(actor_id=user.id, action="WORKSPACE_GATEWAY_SESSION_ISSUED", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"grant_id": grant.id, "expires_at": grant.expires_at.isoformat()})))
    db.commit()
    db.refresh(grant)
    return workspace, grant, raw_token


def resolve_gateway_token_context(workspace_id: int, token: str, origin: str | None, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, User]:
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    grant = db.scalar(select(WorkspaceAccessGrant).where(
        WorkspaceAccessGrant.workspace_id == workspace_id,
        WorkspaceAccessGrant.token_hash == hash_session_token(token),
        WorkspaceAccessGrant.revoked_at.is_(None),
    )) if token else None
    now = datetime.now(timezone.utc)
    session = db.get(UserSession, grant.session_id) if grant else None
    user = db.get(User, grant.user_id) if grant else None
    session_expiry = fixed_session_expiry(session.created_at, session.expires_at) if session else None
    if not grant or not session or session.revoked_at is not None or not session_expiry or session_expiry <= now or not user or not user.is_active or aware(grant.expires_at) <= now:
        raise HTTPException(401, "Workspace-Gateway-Session ist ungültig oder abgelaufen.")
    if grant.origin and origin and grant.origin != origin:
        raise HTTPException(403, "Origin stimmt nicht mit der Gateway-Session überein.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE} or not workspace.workspace_url:
        raise HTTPException(409, "Der Workspace ist derzeit nicht erreichbar.")
    settings = get_settings()
    if not settings.workspace_runtime_gateway_ready:
        raise HTTPException(503, "Workspace-Gateway ist noch nicht betriebsbereit.")
    grant.last_used_at = now
    db.commit()
    return workspace, grant, user


def resolve_gateway_context(workspace_id: int, request: Request, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, User]:
    token = request.cookies.get(gateway_cookie_name(workspace_id), "")
    authorization = request.headers.get("authorization", "")
    if not token and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return resolve_gateway_token_context(workspace_id, token, request.headers.get("origin"), db)


def proxy_headers(headers: Any) -> dict[str, str]:
    return {key: value for key, value in headers.items() if key.lower() not in HOP_BY_HOP_HEADERS}


def runtime_cookie_header(headers: Any) -> str | None:
    """Forward only OpenVSCode's browser cookie, never CraftHub session cookies."""
    values: list[str] = []
    for item in (headers.get("cookie", "") or "").split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name == "vscode-tkn" and value:
            values.append(f"{name}={value}")
    return "; ".join(values) or None


def runtime_cookie_is_current(workspace: Workspace, headers: Any) -> bool:
    return runtime_cookie_for_workspace(workspace, headers) is not None


def runtime_cookie_for_workspace(workspace: Workspace, headers: Any) -> str | None:
    runtime_token = dict(parse_qsl(urlparse(workspace.workspace_url or "").query)).get("tkn")
    if not runtime_token:
        return None
    for item in (headers.get("cookie", "") or "").split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name == "vscode-tkn" and hmac.compare_digest(value, runtime_token):
            return f"vscode-tkn={value}"
    return None


def gateway_target(workspace: Workspace, path: str, query: str, *, include_runtime_token: bool = True) -> str:
    parsed = urlparse(workspace.workspace_url or "")
    base_path = parsed.path.rstrip("/")
    safe_path = "/" + path.lstrip("/") if path else "/"
    runtime_query = parsed.query if include_runtime_token else ""
    combined_query = "&".join(item for item in (runtime_query, query) if item)
    gateway_prefix = gateway_path(workspace.id)
    return urlunsplit((parsed.scheme, parsed.netloc, f"{base_path}{gateway_prefix}{safe_path}", combined_query, ""))


def gateway_redirect_location(workspace_id: int, workspace: Workspace, location: str | None) -> str:
    """Rewrite safe runtime redirects back through the authenticated CraftHub gateway."""
    if not location:
        raise HTTPException(502, "Workspace-Gateway lieferte eine ungültige Weiterleitung.")
    runtime = urlparse(workspace.workspace_url or "")
    resolved = urlparse(urljoin(workspace.workspace_url or "", location))
    if (resolved.scheme, resolved.netloc) != (runtime.scheme, runtime.netloc):
        raise HTTPException(502, "Weiterleitung aus der Runtime zeigt auf ein nicht erlaubtes Ziel.")
    query = [(key, value) for key, value in parse_qsl(resolved.query, keep_blank_values=True) if key != "tkn"]
    safe_path = resolved.path or "/"
    public_prefix = gateway_path(workspace_id)
    if safe_path == public_prefix:
        public_path = f"{public_prefix}/"
    elif safe_path.startswith(f"{public_prefix}/"):
        public_path = safe_path
    else:
        public_path = f"{public_prefix}{safe_path}"
    return urlunsplit(("", "", public_path, urlencode(query), resolved.fragment))


async def proxy_gateway_http(request: Request, workspace_id: int, path: str, db: Session):
    workspace, _, _ = resolve_gateway_context(workspace_id, request, db)
    body = await request.body()
    if len(body) > 16 * 1024 * 1024:
        raise HTTPException(413, "Gateway-Anfrage ist zu groß.")
    runtime_cookie = runtime_cookie_for_workspace(workspace, request.headers)
    target = gateway_target(workspace, path, request.url.query, include_runtime_token=runtime_cookie is None)
    client = httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=httpx.Timeout(15.0, connect=5.0))
    try:
        upstream_headers = proxy_headers(request.headers)
        if runtime_cookie:
            upstream_headers["cookie"] = runtime_cookie
        upstream_request = client.build_request(request.method, target, headers=upstream_headers, content=body)
        upstream = await client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(502, "Workspace-Gateway konnte die Runtime nicht erreichen.") from exc
    response_headers = {key: value for key, value in upstream.headers.items() if key.lower() not in HOP_BY_HOP_HEADERS and key.lower() != "location"}
    if upstream.status_code in {301, 302, 303, 307, 308}:
        response_headers["location"] = gateway_redirect_location(workspace_id, workspace, upstream.headers.get("location"))

    async def stream():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(stream(), status_code=upstream.status_code, headers=response_headers)


def websocket_headers(headers: Any) -> dict[str, str]:
    excluded = HOP_BY_HOP_HEADERS | {"cookie", "authorization", "origin", "content-length", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol"}
    return {key: value for key, value in headers.items() if key.lower() not in excluded}


async def proxy_gateway_websocket(websocket: WebSocket, workspace_id: int, path: str, db: Session) -> None:
    token = websocket.cookies.get(gateway_cookie_name(workspace_id), "")
    authorization = websocket.headers.get("authorization", "")
    if not token and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    try:
        workspace, _, _ = resolve_gateway_token_context(workspace_id, token, websocket.headers.get("origin"), db)
    except HTTPException:
        await websocket.close(code=4401)
        return
    runtime_cookie = runtime_cookie_for_workspace(workspace, websocket.headers)
    target = gateway_target(workspace, path, websocket.url.query, include_runtime_token=runtime_cookie is None).replace("http://", "ws://", 1).replace("https://", "wss://", 1)
    try:
        from websockets.asyncio.client import connect

        upstream_headers = websocket_headers(websocket.headers)
        if runtime_cookie:
            upstream_headers["cookie"] = runtime_cookie
        async with connect(target, additional_headers=upstream_headers, open_timeout=5, close_timeout=2, max_size=16 * 1024 * 1024) as upstream:
            await websocket.accept()

            async def browser_to_runtime() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        break
                    if message.get("text") is not None:
                        await upstream.send(message["text"])
                    elif message.get("bytes") is not None:
                        await upstream.send(message["bytes"])

            async def runtime_to_browser() -> None:
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            tasks = [asyncio.create_task(browser_to_runtime()), asyncio.create_task(runtime_to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                if task.exception() and not isinstance(task.exception(), WebSocketDisconnect):
                    raise task.exception()
    except Exception:
        if websocket.client_state.name == "CONNECTED":
            await websocket.close(code=1011)


def project_role(db: Session, project_id: int, user_id: int) -> ProjectRole | None:
    project = db.get(Project, project_id)
    if project and project.owner_id == user_id:
        return ProjectRole.OWNER
    return db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id))


def serialize(workspace: Workspace, db: Session) -> dict:
    owner = db.get(User, workspace.owner_id)
    gateway_origin = get_settings().workspace_runtime_gateway_origin
    gateway_ready = bool(workspace.workspace_url and gateway_origin and get_settings().workspace_runtime_gateway_ready and workspace.status in {WorkspaceStatus.RUNNING.value, WorkspaceStatus.IDLE.value})
    return {
        "id": workspace.id,
        "name": workspace.name,
        "profile": workspace.profile,
        "status": workspace.status,
        "runtime_provider": workspace.runtime_provider,
        "gateway_ready": gateway_ready,
        "gateway_path": gateway_path(workspace.id) if gateway_ready else None,
        "owner": {"id": owner.id, "username": owner.username} if owner else None,
        "project_id": workspace.project_id,
        "task_id": workspace.task_id,
        "resource_policy": json.loads(workspace.resource_policy or "{}"),
        "failure_reason": workspace.failure_reason,
        "last_activity_at": workspace.last_activity_at,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role not in {Role.OWNER.value, Role.DEVELOPER.value} and not workspace_manager(db, user):
        raise HTTPException(403, "Nur Entwickler oder berechtigte Nutzer dürfen Workspaces anlegen.")
    if payload.project_id is not None:
        project = db.get(Project, payload.project_id)
        if not project:
            raise HTTPException(404, "Projekt nicht gefunden.")
        if project_role(db, project.id, user.id) is None and not workspace_manager(db, user):
            raise HTTPException(403, "Du bist kein Mitglied dieses Projekts.")
    if payload.task_id is not None:
        task = db.get(DeveloperTask, payload.task_id)
        if not task:
            raise HTTPException(404, "Aufgabe nicht gefunden.")
        if not workspace_manager(db, user) and user.id not in {task.creator_id, task.assignee_id}:
            raise HTTPException(403, "Diese Aufgabe gehört nicht zu deinem Arbeitsbereich.")
        if payload.project_id is not None and task.project_id not in {None, payload.project_id}:
            raise HTTPException(409, "Aufgabe und Projekt passen nicht zusammen.")
    workspace = Workspace(owner_id=user.id, project_id=payload.project_id, task_id=payload.task_id, name=payload.name.strip(), profile=payload.profile, resource_policy=json.dumps(payload.resource_policy.model_dump()), status=WorkspaceStatus.REQUESTED)
    db.add(workspace)
    db.flush()
    db.add(AuditLog(actor_id=user.id, action="WORKSPACE_CREATED", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"profile": payload.profile.value, "project_id": payload.project_id})))
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)


@router.get("")
def list_workspaces(user: User = Depends(current_user), db: Session = Depends(get_db), include_deleted: bool = Query(default=False)):
    query = select(Workspace).order_by(Workspace.updated_at.desc())
    if not workspace_manager(db, user):
        query = query.where(Workspace.owner_id == user.id)
    if not include_deleted:
        query = query.where(Workspace.status != WorkspaceStatus.DELETED.value)
    return [serialize(item, db) for item in db.scalars(query).all()]


@router.get("/runtime/capability")
def runtime_capability(_: User = Depends(current_user), db: Session = Depends(get_db)):
    """Expose only the safe runtime readiness state, never provider secrets."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    worker_verified = bool(db.scalar(select(RuntimeWorker.id).where(
        RuntimeWorker.provider == settings.workspace_runtime_provider.strip().lower(),
        RuntimeWorker.revoked_at.is_(None),
        RuntimeWorker.verified_at.is_not(None),
        RuntimeWorker.session_expires_at.is_not(None),
        RuntimeWorker.session_expires_at > now,
    )))
    return get_runtime_capability(settings, worker_verified=worker_verified).as_dict()


@router.post("/runtime/handshake/challenge")
def runtime_handshake_challenge(payload: RuntimeHandshakeChallenge, request: Request, db: Session = Depends(get_db)):
    """Issue a one-time challenge to a private runtime worker."""
    del request
    secret = _runtime_worker_secret()
    _configured_provider(payload.provider)
    now = datetime.now(timezone.utc)
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == payload.worker_id))
    if worker and worker.revoked_at is not None:
        raise HTTPException(403, "Dieser Runtime-Worker wurde widerrufen.")
    if not worker:
        worker = RuntimeWorker(worker_id=payload.worker_id, provider=payload.provider)
        db.add(worker)
    elif worker.provider != payload.provider:
        raise HTTPException(409, "Worker-ID ist bereits an einen anderen Provider gebunden.")
    nonce = secrets.token_urlsafe(32)
    worker.challenge_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    worker.challenge_created_at = now
    worker.challenge_expires_at = now + timedelta(seconds=get_settings().workspace_runtime_handshake_ttl_seconds)
    worker.session_token_hash = None
    worker.session_expires_at = None
    db.commit()
    return {"worker_id": worker.worker_id, "provider": worker.provider, "nonce": nonce, "timestamp": int(now.timestamp()), "expires_at": worker.challenge_expires_at}


@router.post("/runtime/handshake/verify")
def runtime_handshake_verify(payload: RuntimeHandshakeVerify, db: Session = Depends(get_db)):
    """Verify the worker proof and issue a short-lived internal runtime session."""
    secret = _runtime_worker_secret()
    _configured_provider(payload.provider)
    worker = db.scalar(select(RuntimeWorker).where(RuntimeWorker.worker_id == payload.worker_id, RuntimeWorker.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    if not worker or worker.provider != payload.provider or not worker.challenge_hash or not worker.challenge_expires_at:
        raise HTTPException(401, "Runtime-Handshake ist ungültig.")
    if aware(worker.challenge_expires_at) <= now or not hmac.compare_digest(worker.challenge_hash, hashlib.sha256(payload.nonce.encode("utf-8")).hexdigest()):
        raise HTTPException(401, "Runtime-Challenge ist ungültig oder abgelaufen.")
    if abs(int(now.timestamp()) - payload.timestamp) > get_settings().workspace_runtime_request_skew_seconds:
        raise HTTPException(401, "Runtime-Handshake liegt außerhalb des erlaubten Zeitfensters.")
    expected = _runtime_signature(payload.worker_id, payload.provider, payload.nonce, payload.timestamp, secret)
    if not hmac.compare_digest(expected, payload.signature):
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


@router.post("/runtime/queue/claim")
def claim_runtime_queue(payload: RuntimeQueueClaim, request: Request, db: Session = Depends(get_db)):
    """Let a verified worker exclusively claim queued workspaces."""
    worker = require_runtime_callback(request, db)
    require_runtime_ready(db, worker)
    now = datetime.now(timezone.utc)
    candidates = db.scalars(
        select(Workspace)
        .where(Workspace.status == WorkspaceStatus.QUEUED.value)
        .order_by(Workspace.created_at.asc())
        .limit(payload.max_items)
        .with_for_update(skip_locked=True)
    ).all()
    leases: list[dict] = []
    for workspace in candidates:
        active_lease = db.scalar(select(RuntimeWorkspaceLease).where(
            RuntimeWorkspaceLease.workspace_id == workspace.id,
            RuntimeWorkspaceLease.released_at.is_(None),
            RuntimeWorkspaceLease.expires_at > now,
        ))
        if active_lease:
            # QUEUED is an explicit lifecycle reset. A previous worker lease
            # can no longer own this workspace and must not block re-claiming.
            active_lease.released_at = now
        stale_lease = db.scalar(select(RuntimeWorkspaceLease).where(
            RuntimeWorkspaceLease.workspace_id == workspace.id,
            RuntimeWorkspaceLease.released_at.is_(None),
        ))
        if stale_lease:
            stale_lease.released_at = now
        raw_lease_token = new_session_token()
        lease = RuntimeWorkspaceLease(
            workspace_id=workspace.id,
            runtime_worker_id=worker.id,
            lease_token_hash=hash_session_token(raw_lease_token),
            lease_seconds=payload.lease_seconds,
            expires_at=now + timedelta(seconds=payload.lease_seconds),
        )
        workspace.runtime_provider = worker.provider
        workspace.status = WorkspaceStatus.PROVISIONING
        workspace.last_activity_at = now
        db.add(lease)
        db.add(AuditLog(actor_id=None, action="WORKSPACE_RUNTIME_LEASED", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"worker_id": worker.worker_id, "lease_seconds": payload.lease_seconds})))
        db.flush()
        leases.append({"lease_id": lease.id, "workspace_id": workspace.id, "lease_token": raw_lease_token, "expires_at": lease.expires_at, "workspace": serialize(workspace, db)})
    db.commit()
    return {"leases": leases}


@router.post("/runtime/reconcile")
def reconcile_runtime(payload: RuntimeReconcileRequest, request: Request, db: Session = Depends(get_db)):
    require_runtime_callback(request, db)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=payload.idle_after_minutes)
    candidates = db.scalars(select(Workspace).where(Workspace.status.in_([WorkspaceStatus.RUNNING.value, WorkspaceStatus.IDLE.value]))).all()
    suspending: list[int] = []
    for workspace in candidates:
        if aware(workspace.last_activity_at) >= cutoff:
            continue
        workspace.status = WorkspaceStatus.SUSPENDING
        suspending.append(workspace.id)
        db.add(AuditLog(actor_id=None, action="WORKSPACE_IDLE_SUSPENDING", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"idle_after_minutes": payload.idle_after_minutes})))
    db.commit()
    return {"status": "ok", "suspending": suspending, "cutoff": cutoff}


@router.post("/gateway/validate")
def validate_gateway_token(payload: GatewayTokenRequest, request: Request, db: Session = Depends(get_db)):
    origin = validate_origin(request)
    now = datetime.now(timezone.utc)
    grant = db.scalar(select(WorkspaceAccessGrant).where(WorkspaceAccessGrant.token_hash == hash_session_token(payload.token), WorkspaceAccessGrant.revoked_at.is_(None)))
    if not grant or aware(grant.expires_at) <= now:
        raise HTTPException(401, "Workspace-Zugriffstoken ist ungültig oder abgelaufen.")
    if grant.origin and origin and grant.origin != origin:
        raise HTTPException(403, "Origin stimmt nicht mit dem ausgestellten Workspace-Token überein.")
    session = db.get(UserSession, grant.session_id)
    user = db.get(User, grant.user_id)
    workspace = db.get(Workspace, grant.workspace_id)
    session_expiry = fixed_session_expiry(session.created_at, session.expires_at) if session else None
    if not session or session.revoked_at is not None or not session_expiry or session_expiry <= now or not user or not user.is_active or not workspace:
        raise HTTPException(401, "Workspace-Zugriff ist nicht mehr gültig.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE}:
        raise HTTPException(409, "Der Workspace ist derzeit nicht erreichbar.")
    settings = get_settings()
    if not settings.workspace_runtime_gateway_origin or not settings.workspace_runtime_gateway_ready:
        raise HTTPException(503, "Workspace-Gateway ist noch nicht konfiguriert.")
    grant.last_used_at = now
    db.commit()
    return {"status": "ok", "workspace_id": workspace.id, "user_id": user.id, "session_id": session.id, "gateway_path": gateway_path(workspace.id), "gateway_origin": settings.workspace_runtime_gateway_origin, "workspace_status": workspace.status, "expires_at": grant.expires_at}


@router.get("/{workspace_id}")
def get_workspace(workspace_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if not can_access(db, workspace, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Workspace.")
    return serialize(workspace, db)


@router.post("/{workspace_id}/runtime")
def runtime_update(workspace_id: int, payload: RuntimeUpdate, request: Request, db: Session = Depends(get_db)):
    worker = require_runtime_callback(request, db)
    if worker.provider != payload.provider:
        raise HTTPException(409, "Runtime-Provider passt nicht zum authentifizierten Worker.")
    lease = require_workspace_lease(db, workspace_id, worker, payload.lease_token)
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    allowed = {WorkspaceStatus.PROVISIONING, WorkspaceStatus.STARTING, WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE, WorkspaceStatus.STOPPING, WorkspaceStatus.STOPPED, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED}
    if payload.status not in allowed:
        raise HTTPException(409, "Dieser Runtime-Zustand darf nicht vom Provider gesetzt werden.")
    if payload.status in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE} and not payload.workspace_url:
        raise HTTPException(422, "RUNNING oder IDLE benötigt eine IDE-Adresse.")
    validate_runtime_url(payload.workspace_url)
    workspace.runtime_provider = payload.provider
    workspace.workspace_url = payload.workspace_url
    workspace.status = payload.status
    workspace.failure_reason = payload.failure_reason if payload.status == WorkspaceStatus.FAILED else None
    workspace.last_activity_at = utcnow()
    lease.expires_at = utcnow() + timedelta(seconds=lease.lease_seconds)
    if payload.status in {WorkspaceStatus.STOPPED, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED}:
        lease.released_at = utcnow()
    db.add(AuditLog(actor_id=None, action="WORKSPACE_RUNTIME_UPDATE", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"provider": payload.provider, "status": payload.status.value})))
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)


@router.post("/{workspace_id}/runtime/heartbeat")
def runtime_heartbeat(workspace_id: int, payload: RuntimeHeartbeat, request: Request, db: Session = Depends(get_db)):
    worker = require_runtime_callback(request, db)
    if worker.provider != payload.provider:
        raise HTTPException(409, "Runtime-Provider passt nicht zum authentifizierten Worker.")
    lease = require_workspace_lease(db, workspace_id, worker, payload.lease_token)
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if workspace.runtime_provider != payload.provider:
        raise HTTPException(409, "Der Runtime-Provider ist nicht an diesen Workspace gebunden.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.STARTING, WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE}:
        raise HTTPException(409, "Heartbeats sind für diesen Workspace-Zustand nicht zulässig.")
    if payload.workspace_url:
        validate_runtime_url(payload.workspace_url)
        workspace.workspace_url = payload.workspace_url
    now = utcnow()
    workspace.last_activity_at = now
    lease.expires_at = now + timedelta(seconds=lease.lease_seconds)
    db.add(AuditLog(actor_id=None, action="WORKSPACE_RUNTIME_HEARTBEAT", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"provider": payload.provider})))
    db.commit()
    return {"status": "ok", "workspace_id": workspace.id, "workspace_status": workspace.status, "last_activity_at": now}


@router.post("/{workspace_id}/access-token")
def issue_access_token(workspace_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    workspace, grant, raw_token = create_gateway_grant(workspace_id, request, user, db)
    settings = get_settings()
    return {"token": raw_token, "grant_id": grant.id, "workspace_id": workspace.id, "gateway_path": gateway_path(workspace.id), "gateway_origin": settings.workspace_runtime_gateway_origin, "expires_at": grant.expires_at}


@router.post("/{workspace_id}/gateway/session")
def create_gateway_session(workspace_id: int, response: Response, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Create a browser-bound HttpOnly session for the workspace gateway."""
    workspace, grant, raw_token = create_gateway_grant(workspace_id, request, user, db)
    response.set_cookie(
        key=gateway_cookie_name(workspace.id),
        value=raw_token,
        max_age=int(ACCESS_TOKEN_TTL.total_seconds()),
        httponly=True,
        secure=True,
        samesite="strict",
        path=gateway_path(workspace.id),
    )
    return {"workspace_id": workspace.id, "gateway_path": gateway_path(workspace.id), "expires_at": grant.expires_at}


@router.delete("/{workspace_id}/access-grants/{grant_id}", status_code=204)
def revoke_access_token(workspace_id: int, grant_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    workspace = db.get(Workspace, workspace_id)
    if not workspace or not can_access(db, workspace, user):
        raise HTTPException(404, "Workspace nicht gefunden.")
    grant = db.get(WorkspaceAccessGrant, grant_id)
    if not grant or grant.workspace_id != workspace.id or grant.revoked_at is not None:
        raise HTTPException(404, "Workspace-Zugriff nicht gefunden.")
    grant.revoked_at = datetime.now(timezone.utc)
    db.add(AuditLog(actor_id=user.id, action="WORKSPACE_ACCESS_TOKEN_REVOKED", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"grant_id": grant.id})))
    db.commit()


@router.post("/{workspace_id}/transition")
def transition_workspace(workspace_id: int, payload: WorkspaceTransition, user: User = Depends(current_user), db: Session = Depends(get_db)):
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    manager = workspace_manager(db, user)
    if workspace.owner_id != user.id and not manager:
        raise HTTPException(403, "Kein Zugriff auf diesen Workspace.")
    target = payload.status
    current = WorkspaceStatus(workspace.status)
    if target not in VALID_TRANSITIONS.get(current, set()):
        raise HTTPException(409, f"Ungültiger Zustandswechsel: {current.value} → {target.value}.")
    if target in {WorkspaceStatus.PROVISIONING, WorkspaceStatus.STARTING}:
        raise HTTPException(409, "PROVISIONING und STARTING dürfen ausschließlich vom authentifizierten Runtime-Worker gesetzt werden.")
    if target == WorkspaceStatus.RUNNING and not workspace.workspace_url:
        raise HTTPException(409, "RUNNING darf erst nach einer Runtime-Bestätigung mit IDE-Adresse gesetzt werden.")
    user_allowed = {WorkspaceStatus.QUEUED, WorkspaceStatus.IDLE, WorkspaceStatus.RUNNING, WorkspaceStatus.STOPPING}
    if not manager and target not in user_allowed:
        raise HTTPException(403, "Nur Workspace-Manager dürfen diesen Zustand setzen.")
    if target in {WorkspaceStatus.QUARANTINED, WorkspaceStatus.STOPPING, WorkspaceStatus.DELETING} and not (user.role == Role.OWNER.value or has_permission(db, user, "CAN_TERMINATE_WORKSPACES")):
        raise HTTPException(403, "Berechtigung zum Beenden oder Isolieren fehlt.")
    workspace.status = target
    workspace.failure_reason = payload.failure_reason if target == WorkspaceStatus.FAILED else None
    workspace.last_activity_at = utcnow()
    db.add(AuditLog(actor_id=user.id, action="WORKSPACE_STATUS_CHANGED", target_type="WORKSPACE", target_id=str(workspace.id), details=json.dumps({"from": current.value, "to": target.value, "failure_reason": payload.failure_reason})))
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)


@gateway_router.api_route("/workspace-gateway/{workspace_id}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def workspace_gateway_root(workspace_id: int, request: Request, db: Session = Depends(get_db)):
    return await proxy_gateway_http(request, workspace_id, "", db)


@gateway_router.api_route("/workspace-gateway/{workspace_id}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def workspace_gateway_path(workspace_id: int, path: str, request: Request, db: Session = Depends(get_db)):
    return await proxy_gateway_http(request, workspace_id, path, db)


@gateway_router.websocket("/workspace-gateway/{workspace_id}")
async def workspace_gateway_websocket_root(websocket: WebSocket, workspace_id: int, db: Session = Depends(get_db)):
    await proxy_gateway_websocket(websocket, workspace_id, "", db)


@gateway_router.websocket("/workspace-gateway/{workspace_id}/{path:path}")
async def workspace_gateway_websocket_path(websocket: WebSocket, workspace_id: int, path: str, db: Session = Depends(get_db)):
    await proxy_gateway_websocket(websocket, workspace_id, path, db)
