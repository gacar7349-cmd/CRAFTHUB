from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import current_user
from backend.app.auth.models import User
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.developer.center_models import WorkspaceProfile, WorkspaceStatus
from backend.app.workspaces.gateway import (
    ACCESS_TOKEN_TTL,
    active_v2_session,
    create_gateway_grant,
    gateway_cookie_name,
    gateway_path,
    gateway_redirect_location,
    proxy_gateway_http,
    proxy_gateway_websocket,
    runtime_cookie_for_workspace,
    runtime_cookie_header,
    runtime_cookie_is_current,
    resolve_gateway_token,
    validate_origin,
)
from backend.app.workspaces.lifecycle_service import (
    claim_runtime_queue as claim_runtime_queue_service,
    create_workspace as create_workspace_service,
    get_workspace as get_workspace_service,
    list_workspaces as list_workspaces_service,
    reconcile_runtime as reconcile_runtime_service,
    revoke_access_token as revoke_access_token_service,
    runtime_capability as runtime_capability_service,
    runtime_heartbeat as runtime_heartbeat_service,
    runtime_transition_allowed,
    runtime_update as runtime_update_service,
    transition_workspace as transition_workspace_service,
    validate_runtime_url,
)
from backend.app.workspaces.runtime_service import (
    issue_handshake_challenge,
    verify_handshake,
)

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])
gateway_router = APIRouter(tags=["workspace-gateway"])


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


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return create_workspace_service(db, user=user, name=payload.name, profile=payload.profile, project_id=payload.project_id, task_id=payload.task_id, resource_policy=payload.resource_policy.model_dump())


@router.get("")
def list_workspaces(user: User = Depends(current_user), db: Session = Depends(get_db), include_deleted: bool = Query(default=False)):
    return list_workspaces_service(db, user=user, include_deleted=include_deleted)


@router.get("/runtime/capability")
def runtime_capability(_: User = Depends(current_user), db: Session = Depends(get_db)):
    """Expose only the safe runtime readiness state, never provider secrets."""
    return runtime_capability_service(db)


@router.post("/runtime/handshake/challenge")
def runtime_handshake_challenge(payload: RuntimeHandshakeChallenge, request: Request, db: Session = Depends(get_db)):
    """Issue a one-time challenge to a private runtime worker."""
    del request
    return issue_handshake_challenge(payload.worker_id, payload.provider, db)


@router.post("/runtime/handshake/verify")
def runtime_handshake_verify(payload: RuntimeHandshakeVerify, db: Session = Depends(get_db)):
    """Verify the worker proof and issue a short-lived internal runtime session."""
    return verify_handshake(payload.worker_id, payload.provider, payload.nonce, payload.timestamp, payload.signature, db)


@router.post("/runtime/queue/claim")
def claim_runtime_queue(payload: RuntimeQueueClaim, request: Request, db: Session = Depends(get_db)):
    """Let a verified worker exclusively claim queued workspaces."""
    return claim_runtime_queue_service(db, request=request, max_items=payload.max_items, lease_seconds=payload.lease_seconds)


@router.post("/runtime/reconcile")
def reconcile_runtime(payload: RuntimeReconcileRequest, request: Request, db: Session = Depends(get_db)):
    return reconcile_runtime_service(db, request=request, idle_after_minutes=payload.idle_after_minutes)


@router.post("/gateway/validate")
def validate_gateway_token(payload: GatewayTokenRequest, request: Request, db: Session = Depends(get_db)):
    origin = validate_origin(request)
    workspace, grant, user = resolve_gateway_token(payload.token, origin, db)
    settings = get_settings()
    return {"status": "ok", "workspace_id": workspace.id, "user_id": user.id, "session_id": grant.session_id, "gateway_path": gateway_path(workspace.id), "gateway_origin": settings.workspace_runtime_gateway_origin, "workspace_status": workspace.status, "expires_at": grant.expires_at}


@router.get("/{workspace_id}")
def get_workspace(workspace_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return get_workspace_service(db, workspace_id=workspace_id, user=user)


@router.post("/{workspace_id}/runtime")
def runtime_update(workspace_id: int, payload: RuntimeUpdate, request: Request, db: Session = Depends(get_db)):
    return runtime_update_service(db, workspace_id=workspace_id, request=request, provider=payload.provider, status=payload.status, lease_token=payload.lease_token, workspace_url=payload.workspace_url, failure_reason=payload.failure_reason)


@router.post("/{workspace_id}/runtime/heartbeat")
def runtime_heartbeat(workspace_id: int, payload: RuntimeHeartbeat, request: Request, db: Session = Depends(get_db)):
    return runtime_heartbeat_service(db, workspace_id=workspace_id, request=request, provider=payload.provider, lease_token=payload.lease_token, workspace_url=payload.workspace_url)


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
    revoke_access_token_service(db, workspace_id=workspace_id, grant_id=grant_id, user=user)


@router.post("/{workspace_id}/transition")
def transition_workspace(workspace_id: int, payload: WorkspaceTransition, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return transition_workspace_service(db, workspace_id=workspace_id, user=user, target=payload.status, failure_reason=payload.failure_reason)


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
