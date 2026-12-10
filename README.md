# CraftHub 0.1.0

CraftHub is a private collaboration platform for a Minecraft development team.

## Version 0.1.0

Aktueller Entwicklungsstand: FastAPI-Backend, React/Vite-Oberfläche, strukturierte Logs, PostgreSQL/SQLite-Persistenz, Argon2id-Passwörter, geschlossene Registrierung mit Verifizierung und Freigabe, Rollen `OWNER`, `ADMIN`, `DEVELOPER`, `MEMBER`, `GUEST`, Audit-Logs, Messenger, Freunde, private Dateien, Projekte, Developer Center, Benachrichtigungen und kontrollierte Code-Studio-Workspaces.

## Start locally

Einfachster Start: Im Projektordner PowerShell öffnen und `.\start.ps1` ausführen. Das Script startet Docker Compose, falls Docker vorhanden ist. Andernfalls startet es Backend und Frontend lokal und fällt automatisch auf SQLite zurück, falls PostgreSQL auf Port 5432 nicht erreichbar ist.

Backend: `cd C:\\path\\to\\CRAFTHUB; .\\.venv-crafthub\\Scripts\\Activate.ps1; pip install -r backend\\requirements-dev.txt; uvicorn backend.app.main:app --reload`

Frontend: `cd frontend; npm install; npm run dev`

Or run `docker compose up --build`.

The API is at `http://localhost:8000`, docs at `/docs`, and the frontend at `http://localhost:5173`.

See `docs/ARCHITECTURE.md` and `docs/INSTALLATION.md`.

## Authentication API

- `POST /api/v1/auth/register` — creates a pending request.
- `GET /api/v1/auth/verify-email?token=...` — confirms the request email.
- `POST /api/v1/auth/login` and `POST /api/v1/auth/logout` — secure session cookie flow.
- `GET /api/v1/admin/registrations` — Owner/Admin-only request list.
- `POST /api/v1/admin/registrations/{id}/approve` or `/reject` — Owner/Admin decision.
- `GET /api/v1/admin/users` — Benutzerverwaltung für Owner/Admin.
- `PATCH /api/v1/admin/users/{id}/role` — Rollenänderung mit Owner-Schutz.
- `PATCH /api/v1/admin/users/{id}/status` — Account sperren/aktivieren.
- `GET /api/v1/admin/audit-logs` — protokollierte privilegierte Aktionen.

Rollenregeln: `OWNER` hat vollständige Kontrolle. `ADMIN` verwaltet Nutzer und Anfragen, darf aber keine Owner-/Admin-Rollen vergeben oder verändern. `DEVELOPER`, `MEMBER` und `GUEST` erhalten keine Admin-Endpunkte. Der letzte Owner kann nicht entfernt werden.

For local development set `OWNER_EMAIL`, `OWNER_PASSWORD`, and a strong `SECRET_KEY` in `.env`. The Owner is created automatically on startup only when both Owner variables are present. In production, inject these values through a secret manager.
