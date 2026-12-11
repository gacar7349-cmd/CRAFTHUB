"""Authenticated HTTP and WebSocket gateway for private workspaces."""

from __future__ import annotations

import asyncio
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunsplit

import httpx
from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.models import User, UserSession
from backend.app.auth.permissions import has_permission
from backend.app.auth.role_policy import is_owner
from backend.app.auth.security import fixed_session_expiry, hash_session_token, new_session_token
from backend.app.core.config import get_settings
from backend.app.core.audit import add_audit_log
from backend.app.developer.center_models import Workspace, WorkspaceAccessGrant, WorkspaceStatus


ACCESS_TOKEN_TTL = timedelta(minutes=10)
GATEWAY_COOKIE_PREFIX = "crafthub_gateway_"
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "cookie",
    "authorization",
    "x-crafthub-runtime-worker",
    "x-crafthub-runtime-session",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
}


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def gateway_path(workspace_id: int) -> str:
    return f"/workspace-gateway/{workspace_id}"


def gateway_cookie_name(workspace_id: int) -> str:
    return f"{GATEWAY_COOKIE_PREFIX}{workspace_id}"


def validate_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin and origin not in get_settings().cors_origins:
        raise HTTPException(403, "Origin ist für das Workspace-Gateway nicht freigegeben.")
    return origin


def workspace_manager(db: Session, user: User) -> bool:
    return is_owner(user) or has_permission(db, user, "CAN_MANAGE_WORKSPACES")


def can_access_workspace(db: Session, workspace: Workspace, user: User) -> bool:
    return workspace.owner_id == user.id or workspace_manager(db, user)


def active_v2_session(request: Request, user: User, db: Session) -> UserSession:
    value = request.cookies.get("crafthub_session", "")
    if not value.startswith("v2."):
        raise HTTPException(403, "Für Workspace-Zugriff ist eine aktuelle Session erforderlich. Bitte neu anmelden.")
    session = db.scalar(select(UserSession).where(
        UserSession.user_id == user.id,
        UserSession.token_hash == hash_session_token(value[3:]),
        UserSession.revoked_at.is_(None),
    ))
    effective_expiry = fixed_session_expiry(session.created_at, session.expires_at) if session else None
    if not session or not effective_expiry or effective_expiry <= datetime.now(timezone.utc):
        raise HTTPException(401, "Die CraftHub-Session ist abgelaufen.")
    if effective_expiry < _aware(session.expires_at):
        session.expires_at = effective_expiry
    return session


def create_gateway_grant(workspace_id: int, request: Request, user: User, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, str]:
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if not can_access_workspace(db, workspace, user):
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
    add_audit_log(db, actor_id=user.id, action="WORKSPACE_GATEWAY_SESSION_ISSUED", target_type="WORKSPACE", target_id=workspace.id, details={"grant_id": grant.id, "expires_at": grant.expires_at.isoformat()})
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
    if not grant or not session or session.revoked_at is not None or not session_expiry or session_expiry <= now or not user or not user.is_active or _aware(grant.expires_at) <= now:
        raise HTTPException(401, "Workspace-Gateway-Session ist ungültig oder abgelaufen.")
    if grant.origin and origin and grant.origin != origin:
        raise HTTPException(403, "Origin stimmt nicht mit der Gateway-Session überein.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE} or not workspace.workspace_url:
        raise HTTPException(409, "Der Workspace ist derzeit nicht erreichbar.")
    if not get_settings().workspace_runtime_gateway_ready:
        raise HTTPException(503, "Workspace-Gateway ist noch nicht betriebsbereit.")
    grant.last_used_at = now
    db.commit()
    return workspace, grant, user


def resolve_gateway_token(token: str, origin: str | None, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, User]:
    """Resolve a token-only validation request through the same gateway policy."""

    grant = db.scalar(select(WorkspaceAccessGrant).where(
        WorkspaceAccessGrant.token_hash == hash_session_token(token),
        WorkspaceAccessGrant.revoked_at.is_(None),
    )) if token else None
    if not grant:
        raise HTTPException(401, "Workspace-Zugriffstoken ist ungültig oder abgelaufen.")
    return resolve_gateway_token_context(grant.workspace_id, token, origin, db)


def _token_from_headers(headers: Any, workspace_id: int) -> str:
    token = headers.get("cookie", "")
    for item in token.split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name == gateway_cookie_name(workspace_id):
            return value
    authorization = headers.get("authorization", "")
    return authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""


def resolve_gateway_context(workspace_id: int, request: Request, db: Session) -> tuple[Workspace, WorkspaceAccessGrant, User]:
    return resolve_gateway_token_context(workspace_id, _token_from_headers(request.headers, workspace_id), request.headers.get("origin"), db)


def proxy_headers(headers: Any) -> dict[str, str]:
    return {key: value for key, value in headers.items() if key.lower() not in HOP_BY_HOP_HEADERS}


def runtime_cookie_header(headers: Any) -> str | None:
    values: list[str] = []
    for item in (headers.get("cookie", "") or "").split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name == "vscode-tkn" and value:
            values.append(f"{name}={value}")
    return "; ".join(values) or None


def runtime_cookie_for_workspace(workspace: Workspace, headers: Any) -> str | None:
    runtime_token = dict(parse_qsl(urlparse(workspace.workspace_url or "").query)).get("tkn")
    if not runtime_token:
        return None
    for item in (headers.get("cookie", "") or "").split(";"):
        name, separator, value = item.strip().partition("=")
        if separator and name == "vscode-tkn" and hmac.compare_digest(value, runtime_token):
            return f"vscode-tkn={value}"
    return None


def runtime_cookie_is_current(workspace: Workspace, headers: Any) -> bool:
    return runtime_cookie_for_workspace(workspace, headers) is not None


def gateway_target(workspace: Workspace, path: str, query: str, *, include_runtime_token: bool = True) -> str:
    parsed = urlparse(workspace.workspace_url or "")
    base_path = parsed.path.rstrip("/")
    safe_path = "/" + path.lstrip("/") if path else "/"
    safe_query = urlencode([(key, value) for key, value in parse_qsl(query, keep_blank_values=True) if key != "tkn"])
    runtime_query = parsed.query if include_runtime_token else ""
    combined_query = "&".join(item for item in (runtime_query, safe_query) if item)
    return urlunsplit((parsed.scheme, parsed.netloc, f"{base_path}{gateway_path(workspace.id)}{safe_path}", combined_query, ""))


def gateway_redirect_location(workspace_id: int, workspace: Workspace, location: str | None) -> str:
    if not location:
        raise HTTPException(502, "Workspace-Gateway lieferte eine ungültige Weiterleitung.")
    runtime = urlparse(workspace.workspace_url or "")
    resolved = urlparse(urljoin(workspace.workspace_url or "", location))
    if (resolved.scheme, resolved.netloc) != (runtime.scheme, runtime.netloc):
        raise HTTPException(502, "Weiterleitung aus der Runtime zeigt auf ein nicht erlaubtes Ziel.")
    query = [(key, value) for key, value in parse_qsl(resolved.query, keep_blank_values=True) if key != "tkn"]
    safe_path = resolved.path or "/"
    public_prefix = gateway_path(workspace_id)
    public_path = f"{public_prefix}/" if safe_path == public_prefix else (safe_path if safe_path.startswith(f"{public_prefix}/") else f"{public_prefix}{safe_path}")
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
        upstream = await client.send(client.build_request(request.method, target, headers=upstream_headers, content=body), stream=True)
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
    excluded = HOP_BY_HOP_HEADERS | {"origin", "content-length", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol"}
    return {key: value for key, value in headers.items() if key.lower() not in excluded}


async def proxy_gateway_websocket(websocket: WebSocket, workspace_id: int, path: str, db: Session) -> None:
    token = _token_from_headers(websocket.headers, workspace_id)
    try:
        workspace, _, _ = resolve_gateway_token_context(workspace_id, token, websocket.headers.get("origin"), db)
    except HTTPException as exc:
        await websocket.close(code=4403 if exc.status_code == 403 else 4401)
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
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if task.exception() and not isinstance(task.exception(), WebSocketDisconnect):
                    raise task.exception()
    except Exception:
        if websocket.client_state.name == "CONNECTED":
            await websocket.close(code=1011)
