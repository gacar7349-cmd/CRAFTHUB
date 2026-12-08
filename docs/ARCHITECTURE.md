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
