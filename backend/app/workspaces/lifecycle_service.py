import ipaddress
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlparse

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth.models import Role, User
from backend.app.auth.permissions import has_permission
from backend.app.auth.role_policy import is_owner
from backend.app.auth.security import hash_session_token, new_session_token
from backend.app.core.audit import add_audit_log
from backend.app.core.config import get_settings
from backend.app.developer.center_models import (
    DeveloperTask,
    RuntimeWorker,
    RuntimeWorkspaceLease,
    Workspace,
    WorkspaceAccessGrant,
    WorkspaceProfile,
    WorkspaceStatus,
    utcnow,
)
from backend.app.projects.access import project_role
from backend.app.projects.models import Project
from backend.app.runtime.capabilities import get_runtime_capability
from backend.app.workspaces.gateway import can_access_workspace as can_access, gateway_path, workspace_manager
from backend.app.workspaces.runtime_service import require_runtime_callback, require_runtime_ready, require_workspace_lease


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


def runtime_transition_allowed(current: WorkspaceStatus, target: WorkspaceStatus) -> bool:
    if current == target:
        return True
    if current in {WorkspaceStatus.DELETED, WorkspaceStatus.DELETING}:
        return False
    if current == WorkspaceStatus.SUSPENDING and target == WorkspaceStatus.RUNNING:
        return True
    if target in {WorkspaceStatus.FAILED, WorkspaceStatus.STOPPED}:
        return True
    return target in VALID_TRANSITIONS.get(current, set())


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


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
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise HTTPException(422, "Runtime-IP ist für das Gateway nicht zulässig.")
    return value


def serialize(workspace: Workspace, db: Session) -> dict:
    owner = db.get(User, workspace.owner_id)
    settings = get_settings()
    gateway_ready = bool(workspace.workspace_url and settings.workspace_runtime_gateway_origin and settings.workspace_runtime_gateway_ready and workspace.status in {WorkspaceStatus.RUNNING.value, WorkspaceStatus.IDLE.value})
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


def create_workspace(db: Session, *, user: User, name: str, profile: WorkspaceProfile, project_id: int | None, task_id: int | None, resource_policy: dict) -> dict:
    if user.role not in {Role.OWNER.value, Role.DEVELOPER.value} and not workspace_manager(db, user):
        raise HTTPException(403, "Nur Entwickler oder berechtigte Nutzer dürfen Workspaces anlegen.")
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project:
            raise HTTPException(404, "Projekt nicht gefunden.")
        if project_role(db, project.id, user.id) is None and not workspace_manager(db, user):
            raise HTTPException(403, "Du bist kein Mitglied dieses Projekts.")
    if task_id is not None:
        task = db.get(DeveloperTask, task_id)
        if not task:
            raise HTTPException(404, "Aufgabe nicht gefunden.")
        if not workspace_manager(db, user) and user.id not in {task.creator_id, task.assignee_id}:
            raise HTTPException(403, "Diese Aufgabe gehört nicht zu deinem Arbeitsbereich.")
        if project_id is not None and task.project_id not in {None, project_id}:
            raise HTTPException(409, "Aufgabe und Projekt passen nicht zusammen.")
    workspace = Workspace(owner_id=user.id, project_id=project_id, task_id=task_id, name=name.strip(), profile=profile, resource_policy=json.dumps(resource_policy), status=WorkspaceStatus.REQUESTED)
    db.add(workspace)
    db.flush()
    add_audit_log(db, actor_id=user.id, action="WORKSPACE_CREATED", target_type="WORKSPACE", target_id=workspace.id, details={"profile": profile.value, "project_id": project_id})
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)


def list_workspaces(db: Session, *, user: User, include_deleted: bool) -> list[dict]:
    query = select(Workspace).order_by(Workspace.updated_at.desc())
    if not workspace_manager(db, user):
        query = query.where(Workspace.owner_id == user.id)
    if not include_deleted:
        query = query.where(Workspace.status != WorkspaceStatus.DELETED.value)
    return [serialize(item, db) for item in db.scalars(query).all()]


def runtime_capability(db: Session) -> dict:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    worker_verified = bool(db.scalar(select(RuntimeWorker.id).where(RuntimeWorker.provider == settings.workspace_runtime_provider.strip().lower(), RuntimeWorker.revoked_at.is_(None), RuntimeWorker.verified_at.is_not(None), RuntimeWorker.session_expires_at.is_not(None), RuntimeWorker.session_expires_at > now)))
    return get_runtime_capability(settings, worker_verified=worker_verified).as_dict()


def claim_runtime_queue(db: Session, *, request: Request, max_items: int, lease_seconds: int) -> dict:
    worker = require_runtime_callback(request, db)
    require_runtime_ready(worker)
    now = datetime.now(timezone.utc)
    candidates = db.scalars(select(Workspace).where(Workspace.status == WorkspaceStatus.QUEUED.value).order_by(Workspace.created_at.asc()).limit(max_items).with_for_update(skip_locked=True)).all()
    leases: list[dict] = []
    for workspace in candidates:
        active_lease = db.scalar(select(RuntimeWorkspaceLease).where(RuntimeWorkspaceLease.workspace_id == workspace.id, RuntimeWorkspaceLease.released_at.is_(None), RuntimeWorkspaceLease.expires_at > now))
        if active_lease:
            active_lease.released_at = now
        stale_lease = db.scalar(select(RuntimeWorkspaceLease).where(RuntimeWorkspaceLease.workspace_id == workspace.id, RuntimeWorkspaceLease.released_at.is_(None)))
        if stale_lease:
            stale_lease.released_at = now
        raw_lease_token = new_session_token()
        lease = RuntimeWorkspaceLease(workspace_id=workspace.id, runtime_worker_id=worker.id, lease_token_hash=hash_session_token(raw_lease_token), lease_seconds=lease_seconds, expires_at=now + timedelta(seconds=lease_seconds))
        workspace.runtime_provider = worker.provider
        workspace.status = WorkspaceStatus.PROVISIONING
        workspace.last_activity_at = now
        db.add(lease)
        add_audit_log(db, actor_id=None, action="WORKSPACE_RUNTIME_LEASED", target_type="WORKSPACE", target_id=workspace.id, details={"worker_id": worker.worker_id, "lease_seconds": lease_seconds})
        db.flush()
        leases.append({"lease_id": lease.id, "workspace_id": workspace.id, "lease_token": raw_lease_token, "expires_at": lease.expires_at, "workspace": serialize(workspace, db)})
    db.commit()
    return {"leases": leases}


def reconcile_runtime(db: Session, *, request: Request, idle_after_minutes: int) -> dict:
    require_runtime_callback(request, db)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=idle_after_minutes)
    candidates = db.scalars(select(Workspace).where(Workspace.status.in_([WorkspaceStatus.RUNNING.value, WorkspaceStatus.IDLE.value]))).all()
    suspending: list[int] = []
    for workspace in candidates:
        if aware(workspace.last_activity_at) >= cutoff:
            continue
        workspace.status = WorkspaceStatus.SUSPENDING
        suspending.append(workspace.id)
        add_audit_log(db, actor_id=None, action="WORKSPACE_IDLE_SUSPENDING", target_type="WORKSPACE", target_id=workspace.id, details={"idle_after_minutes": idle_after_minutes})
    db.commit()
    return {"status": "ok", "suspending": suspending, "cutoff": cutoff}


def get_workspace(db: Session, *, workspace_id: int, user: User) -> dict:
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if not can_access(db, workspace, user):
        raise HTTPException(403, "Kein Zugriff auf diesen Workspace.")
    return serialize(workspace, db)


def runtime_update(db: Session, *, workspace_id: int, request: Request, provider: str, status: WorkspaceStatus, lease_token: str, workspace_url: str | None, failure_reason: str | None) -> dict:
    worker = require_runtime_callback(request, db)
    if worker.provider != provider:
        raise HTTPException(409, "Runtime-Provider passt nicht zum authentifizierten Worker.")
    lease = require_workspace_lease(workspace_id, worker, lease_token, db)
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    allowed = {WorkspaceStatus.PROVISIONING, WorkspaceStatus.STARTING, WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE, WorkspaceStatus.STOPPING, WorkspaceStatus.STOPPED, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED}
    if status not in allowed:
        raise HTTPException(409, "Dieser Runtime-Zustand darf nicht vom Provider gesetzt werden.")
    current = WorkspaceStatus(workspace.status)
    if not runtime_transition_allowed(current, status):
        raise HTTPException(409, f"Ungültiger Runtime-Zustandswechsel: {current.value} → {status.value}.")
    if workspace.runtime_provider != provider:
        raise HTTPException(409, "Der Runtime-Provider ist nicht an diesen Workspace gebunden.")
    if status in {WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE} and not workspace_url:
        raise HTTPException(422, "RUNNING oder IDLE benötigt eine IDE-Adresse.")
    validate_runtime_url(workspace_url)
    workspace.runtime_provider = provider
    workspace.workspace_url = workspace_url
    workspace.status = status
    workspace.failure_reason = failure_reason if status == WorkspaceStatus.FAILED else None
    workspace.last_activity_at = utcnow()
    lease.expires_at = utcnow() + timedelta(seconds=lease.lease_seconds)
    if status in {WorkspaceStatus.STOPPED, WorkspaceStatus.FAILED, WorkspaceStatus.QUARANTINED}:
        lease.released_at = utcnow()
    add_audit_log(db, actor_id=None, action="WORKSPACE_RUNTIME_UPDATE", target_type="WORKSPACE", target_id=workspace.id, details={"provider": provider, "status": status.value})
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)


def runtime_heartbeat(db: Session, *, workspace_id: int, request: Request, provider: str, lease_token: str, workspace_url: str | None) -> dict:
    worker = require_runtime_callback(request, db)
    if worker.provider != provider:
        raise HTTPException(409, "Runtime-Provider passt nicht zum authentifizierten Worker.")
    lease = require_workspace_lease(workspace_id, worker, lease_token, db)
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    if workspace.runtime_provider != provider:
        raise HTTPException(409, "Der Runtime-Provider ist nicht an diesen Workspace gebunden.")
    if WorkspaceStatus(workspace.status) not in {WorkspaceStatus.STARTING, WorkspaceStatus.RUNNING, WorkspaceStatus.IDLE}:
        raise HTTPException(409, "Heartbeats sind für diesen Workspace-Zustand nicht zulässig.")
    if workspace_url:
        validate_runtime_url(workspace_url)
        workspace.workspace_url = workspace_url
    now = utcnow()
    workspace.last_activity_at = now
    lease.expires_at = now + timedelta(seconds=lease.lease_seconds)
    add_audit_log(db, actor_id=None, action="WORKSPACE_RUNTIME_HEARTBEAT", target_type="WORKSPACE", target_id=workspace.id, details={"provider": provider})
    db.commit()
    return {"status": "ok", "workspace_id": workspace.id, "workspace_status": workspace.status, "last_activity_at": now}


def revoke_access_token(db: Session, *, workspace_id: int, grant_id: int, user: User) -> None:
    workspace = db.get(Workspace, workspace_id)
    if not workspace or not can_access(db, workspace, user):
        raise HTTPException(404, "Workspace nicht gefunden.")
    grant = db.get(WorkspaceAccessGrant, grant_id)
    if not grant or grant.workspace_id != workspace.id or grant.revoked_at is not None:
        raise HTTPException(404, "Workspace-Zugriff nicht gefunden.")
    grant.revoked_at = datetime.now(timezone.utc)
    add_audit_log(db, actor_id=user.id, action="WORKSPACE_ACCESS_TOKEN_REVOKED", target_type="WORKSPACE", target_id=workspace.id, details={"grant_id": grant.id})
    db.commit()


def transition_workspace(db: Session, *, workspace_id: int, user: User, target: WorkspaceStatus, failure_reason: str | None) -> dict:
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(404, "Workspace nicht gefunden.")
    manager = workspace_manager(db, user)
    if workspace.owner_id != user.id and not manager:
        raise HTTPException(403, "Kein Zugriff auf diesen Workspace.")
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
    if target in {WorkspaceStatus.QUARANTINED, WorkspaceStatus.STOPPING, WorkspaceStatus.DELETING} and not (is_owner(user) or has_permission(db, user, "CAN_TERMINATE_WORKSPACES")):
        raise HTTPException(403, "Berechtigung zum Beenden oder Isolieren fehlt.")
    workspace.status = target
    workspace.failure_reason = failure_reason if target == WorkspaceStatus.FAILED else None
    workspace.last_activity_at = utcnow()
    add_audit_log(db, actor_id=user.id, action="WORKSPACE_STATUS_CHANGED", target_type="WORKSPACE", target_id=workspace.id, details={"from": current.value, "to": target.value, "failure_reason": failure_reason})
    db.commit()
    db.refresh(workspace)
    return serialize(workspace, db)
