# CraftHub architecture and roadmap

## Decisions

- FastAPI with versioned `/api/v1` routes; Pydantic contracts; SQLAlchemy 2 and Alembic for persistence.
- PostgreSQL is the source of truth. Redis is ephemeral coordination/cache/rate limiting and never the only copy.
- Secure HttpOnly cookie sessions, Argon2id passwords, CSRF protection for cookie-authenticated writes, and MFA for administrators before production.
- WebSockets are scoped to authenticated conversation members. Persist before acknowledgement and resynchronize by cursor after reconnect.
- Private S3-compatible storage, generated object keys, content validation, quarantine and malware scanning. Uploaded programs are never executed.
- Backend policy checks every protected resource. Frontend visibility is never access control.
- Separate structured access, security, audit, error, and recovery streams with secrets, tokens, passwords and unnecessary message contents redacted.
- Nginx/TLS at the edge, containerized services, encrypted backups and explicit restore verification.

## Current core layout

- `backend/app/core/application.py` is the application-composition root: it owns FastAPI creation, middleware, lifespan and router registration.
- `backend/app/core/database.py` owns the SQLAlchemy engine, sessions, migration bootstrap and seed lifecycle. `backend/app/db.py` remains a compatibility adapter during the migration.
- `backend/app/core/version.py` reads the application version from `VERSION`, so FastAPI metadata and the `/api/v1/meta` endpoint share one source.
- `backend/app/core/http_security.py`, `audit.py`, `config.py` and `logging.py` provide cross-cutting infrastructure without placing it in individual routes.
- `backend/app/core/audit.py` centralizes redacted event creation, category mapping, filtered queries and cursor-based audit pagination for admin, security and Developer Center views.
- `backend/app/notifications/service.py` centralizes notification serialization, recipient ownership checks, unread/read state, cursor pagination and opt-in deduplication.
- `backend/app/realtime/events.py` provides channel-scoped WebSocket delivery with subscriber IDs, excluded-recipient support and dead-connection cleanup. When `REDIS_URL` is configured, it adds optional Redis Pub/Sub fan-out for multiple backend processes; local delivery remains the safe fallback if Redis is unavailable. Its shutdown hook closes active sockets and Redis listeners cleanly. Messaging routes consume this bus instead of owning connection storage.
- `backend/app/auth/service.py` owns login, logout, password changes and user-session lifecycle operations, while `backend/app/auth/policy.py` centralizes age-aware direct-contact decisions and parent-review requirements.
- `backend/app/auth/registration_service.py` centralizes registration, email/parent verification, admin approval, parent-access issuance and rejection; auth routes retain HTTP transport and session-cookie handling.
- `backend/app/auth/parent_service.py` owns parent-grant validation, parent-account lookup, child-grant linking and parent-session creation.
- `backend/app/auth/parent_service.py` also owns parent review decisions for friend, chat and project requests plus child-contact blocking/removal; the parent API keeps the audit and transaction boundary.
- Parent read models for child profiles, contacts, conversations, messages, projects and pending project invitations are also assembled in `backend/app/auth/parent_service.py`, keeping supervision views consistent across clients.
- Parent grant validation, password setup and parent-account authentication are centralized there as well; the API layer retains only cookie transport, audit recording and HTTP composition.
- Parent session revocation and attachment authorization are centralized there too, so a revoked parent session or unrelated file cannot bypass the supervision boundary.
- `backend/app/developer/center_service.py` centralizes Developer Center profiles, skills, skill approvals, permission grants and audit filtering; the route layer keeps payload validation and endpoint composition.
- `backend/app/developer/task_service.py` centralizes task visibility, project access, assignments, comments, status changes, review approvals and task history; Developer Center task routes now only adapt validated payloads to the service.
- Assignment suggestions and Developer audit filtering are served by the same domain services, so scoring, authorization and cursor-based audit queries do not live in the route module.
- `backend/app/developer/bug_service.py` centralizes bug visibility, project/assignee validation, status changes, comments, history and related notifications; the Developer route now only validates HTTP payloads and delegates.
- `backend/app/auth/role_policy.py` centralizes platform-admin detection and safe Owner/Admin role, status and deletion decisions.
- `backend/app/admin/service.py` centralizes administrative user listing, session administration, role/status changes and permanent account cleanup across dependent domains; admin routes keep only payloads and endpoint composition.
- `backend/app/auth/permissions.py` is the single permission decision point for role defaults, project-scoped grants, expiry and deactivated-user denial. Developer Center routes use its shared 403 helper.
- `backend/app/social/service.py` owns username search, friend requests, friendships and block-list transitions; the social router now only adapts HTTP requests to those services.
- `backend/app/messaging/service.py` owns conversation membership, chat-policy checks, message serialization and live-session validation; HTTP and `/api/v2` WebSocket transports reuse the same rules.
- The same messaging service now owns group membership changes, message edit/delete operations, reactions and pin permissions; transport routes only broadcast the resulting event.
- `backend/app/projects/access.py` centralizes project membership lookup, project visibility and project administrator/writer decisions for Developer, Developer Center and Project routes.
- `backend/app/projects/service.py` centralizes project CRUD, member roles, invitations, parent-review checks, notifications, audit events and private-file linking; the Project route now only owns HTTP contracts and service delegation.
- `backend/app/workspaces/gateway.py` owns short-lived workspace grants, v2-session binding, origin checks, runtime-token filtering, private-runtime protection, untrusted-forwarded-header filtering and authenticated HTTP/WebSocket proxying.
- `backend/app/workspaces/lifecycle_service.py` centralizes workspace creation, visibility, runtime leases, heartbeats, reconciliation, lifecycle transitions, runtime URL validation and access-grant revocation; the Workspace API retains contracts and gateway transport only.
- `backend/app/workspaces/runtime_service.py` owns runtime-worker provider binding, one-time HMAC handshakes, short-lived worker sessions and lease authentication. The worker service reports terminal heartbeat failures before cleanup, while the provisioner refuses unowned or incorrectly isolated runtime networks.
- Runtime-worker administration is exposed through the protected admin API: listing never returns secrets, revocation clears sessions and active leases, and restore/revoke actions are audited.
- `backend/app/files/service.py` contains shared private-storage operations. File, messaging, parent and administration routes consume that service instead of importing storage behavior from another API module.

The refactor is incremental: route URLs, database tables and public behavior remain stable while new business services are extracted from the API layer and covered by the existing test suite.

## Risks and mitigations

Private-data leakage: deny by default, object authorization, private storage, short-lived URLs, and authorization tests. Account takeover: Argon2id, rate limiting, session rotation/revocation, verified email and MFA. Malicious uploads: content sniffing, size limits, quarantine and scanning. Realtime duplication: transactional persistence, idempotency keys and ordered cursors. Recovery abuse: allow-listed routines, confirmation for destructive actions, backup preconditions and audits. Privacy conflicts: per-entity retention, export/deletion workflows and documented backup handling.

## Roadmap

1. Foundation (implemented): repository, containers, configuration, logging, health checks, frontend shell.
2. Authentication: closed registration, email verification, 24-hour approval expiry, sessions, roles, recovery.
3. Dashboard/admin: user and registration management, audit history, notifications, settings.
4. Messenger: private/group conversations, WebSockets, attachments, reactions, read state.
5. Files: private storage, folders, resumable uploads, versions, scanning, permissions.
6. Projects: project pages/editor, collaborators, files, visibility and permissions.
7. Developer tools: error center, snippets, notes, issue workflow.
8. System center: live logs, metrics, Guardian, recovery, backup/restore.
9. Production hardening: security/privacy review, performance/E2E tests, TLS deployment, disaster recovery exercise.

The initial migration will cover users, roles/permissions, registration requests, sessions/tokens, conversations/messages, files/projects, notifications, bug reports, system events, audit/recovery events, backups, and preferences with UTC timestamps, foreign keys and explicit indexes.
