# CRAFT HUB

## Release v0.1.4

CraftHub ist eine private Kollaborationsplattform für Minecraft- und Software-Teams. Die Anwendung verbindet sichere Teamkommunikation, Freundschaften, Projekte, Dateien, Entwickleraufgaben und kontrollierte Workspace-Runtimes in einer gemeinsamen Oberfläche.

Die Version `v0.1.4` baut auf dem stabilisierten Messenger- und WebSocket-v2-System auf und ergänzt die strukturierte Core-Architektur, ausgelagerte Admin-, Auth- und Workspace-Dienste, den sicheren Elternzugang sowie zusätzliche Runtime- und Release-Prüfungen.

## Funktionen

### Arbeitsbereich

- persönliches Dashboard mit Schnellzugriffen
- responsive Navigation für Desktop und kleinere Bildschirme
- getrennte Bereiche für Nachrichten, Freunde, Projekte, Dateien, Entwicklung, Verwaltung und Sicherheit
- URL-/Hash-Navigation, sodass Bereiche direkt geöffnet und neu geladen werden können

### Authentifizierung und Sicherheit

- geschlossene Registrierung mit E-Mail-Verifizierung und Freigabe durch `OWNER` oder `ADMIN`
- Rollen `OWNER`, `ADMIN`, `DEVELOPER`, `MEMBER` und `GUEST`
- sichere Session-Cookies und Sitzungsverwaltung
- Argon2id-Passwort-Hashing
- Login-Rate-Limiting nach Benutzerkennung und IP-Adresse
- Passwortwechsel, Sitzungswiderruf und Beenden anderer Sitzungen
- Audit-Protokollierung für privilegierte Aktionen
- serverseitige Berechtigungsprüfung für alle geschützten Ressourcen

### Messenger

- private Konversationen mit Chat-Anfrage und Bestätigung
- Live-Nachrichten über WebSockets
- Nachrichten laden und ältere Nachrichten nachladen
- Nachricht bearbeiten, löschen und anheften
- Emoji-Auswahl mit gruppierten Reaktionen wie `👍²` oder `👍³`
- private Dateiübertragung über die Büroklammer im Composer
- optionale Beschriftung für Dateinachrichten
- Datei-Karten mit Name, Größe und geschütztem Download
- Datei-Zugriff nur für Mitglieder der jeweiligen Konversation
- erlaubte Upload-Typen: JAR, ZIP, RAR, Java, JSON, YAML, TXT, Markdown, Bilder und PDF
- maximales Datei-Limit: 5 GB pro Nutzer und Datei

### Freunde und soziale Funktionen

- Benutzer suchen
- Freundschaftsanfragen senden, annehmen und ablehnen
- Freundesliste verwalten
- Benutzer blockieren und Blockierungen aufheben
- direkte Nachricht aus dem Freundebereich öffnen

### Projekte und Dateien

- private Projekte anlegen
- Projekteinladungen und Projektmitgliedschaften verwalten
- Projektrollen für Mitglieder setzen
- persönliche Dateien hochladen, herunterladen und löschen
- Dateien an Projekte anhängen
- Dateien bleiben standardmäßig privat und sind nicht öffentlich gelistet

### Entwicklerbereich

- Fehlerberichte mit Status, Kommentaren und Verlauf
- Code-Studio-Workspaces anfordern und verwalten
- Entwicklerprofil mit Bio, Zeitzone, GitHub-Benutzername und Verfügbarkeit
- Skills beantragen und bestätigte Skills anzeigen
- Aufgaben erstellen, filtern, zuweisen und bearbeiten
- Aufgaben zur Prüfung einreichen
- Review- und Freigabe-Workflow für berechtigte Rollen
- individuelle Berechtigungen und Developer-Audit für `OWNER`
- übersichtliche Tabs statt einer langen, unübersichtlichen Inhaltsliste

### Runtime-Sicherheit

Code Studio ist standardmäßig deaktiviert. Ein Workspace darf erst als bereit gelten, wenn ein separater Runtime-Provider einen authentifizierten Worker-Handshake, Isolation und ein Gateway nachweist. Docker allein wird nicht als ausreichende Sandbox betrachtet.

Die wichtigsten Schutzmechanismen sind:

- separater Worker-Secret-Handshake mit HMAC
- kurzlebige Worker-Sessions und Lease-Tokens
- keine frei wählbaren Runtime-URLs aus dem Browser
- keine Host-Mounts oder Docker-Socket-Nutzung in der vorgesehenen Sandbox
- Weiterleitung nur über den authentifizierten Workspace-Gateway-Pfad
- Standardwert `WORKSPACE_RUNTIME_PROVIDER=disabled`

Details stehen in [docs/WORKSPACE_RUNTIME.md](docs/WORKSPACE_RUNTIME.md).

## Technischer Aufbau

```
CRAFT HUB
├── backend/              FastAPI-API, Auth, Datenmodelle und Services
│   ├── app/api/          versionierte REST- und WebSocket-Endpunkte
│   ├── app/auth/         Benutzer, Rollen, Sessions und Sicherheit
│   ├── app/messaging/    Konversationen, Nachrichten und Reaktionen
│   ├── app/files/        private Dateiablage
│   ├── app/developer/    Developer Center und Runtime-Unterstützung
│   ├── app/projects/     Projekte und Mitgliedschaften
│   └── tests/            Backend-Tests
├── frontend/             React-/TypeScript-/Vite-Oberfläche
├── infrastructure/       Caddy-Reverse-Proxy
├── docs/                 Installation, Architektur und Deployment
├── docker-compose.yml    PostgreSQL, Redis, Backend und Frontend
└── .env.example          sichere Konfigurationsvorlage ohne echte Secrets
```

### Stack

- Python 3.12
- FastAPI und Uvicorn
- Pydantic Settings
- SQLAlchemy 2 und Alembic
- PostgreSQL als Produktionsdatenbank
- SQLite als lokaler Fallback
- Redis für flüchtige Koordination und Cache-Anwendungsfälle
- React, TypeScript und Vite
- Caddy als Reverse Proxy und TLS-Terminierung
- Argon2id und HttpOnly-Session-Cookies

## Voraussetzungen

Für den empfohlenen lokalen Betrieb:

- Windows, Linux oder macOS
- Docker Desktop mit Docker Compose
- mindestens ein freier Port `80` und `443` für den Caddy-Zugriff

Für den lokalen Fallback ohne Docker zusätzlich:

- Python 3.12
- Node.js und npm
- optional PostgreSQL und Redis

## Schnellstart mit Docker

1. Repository klonen und in den Projektordner wechseln:

```
git clone https://github.com/gacar7349-cmd/CRAFTHUB.git
cd CRAFTHUB
```

2. Beispielkonfiguration kopieren:

```
Copy-Item .env.example .env
```

3. In `.env` mindestens `SECRET_KEY`, `OWNER_EMAIL` und `OWNER_PASSWORD` ändern. Für eine lokale Demo dürfen die Datenbank- und Redis-Werte aus `.env.example` verwendet werden.

4. Dienste starten:

```
docker compose up --build
```

5. Anwendung öffnen:

- Weboberfläche: [http://localhost](http://localhost)
- API-Dokumentation: [http://localhost/docs](http://localhost/docs)
- OpenAPI-Schema: [http://localhost/openapi.json](http://localhost/openapi.json)
- Liveness: [http://localhost/health/live](http://localhost/health/live)
- Readiness: [http://localhost/health/ready](http://localhost/health/ready)
- API-Metadaten: [http://localhost/api/v1/meta](http://localhost/api/v1/meta)

Status prüfen:

```
docker compose ps
docker compose logs -f backend
```

Auf Windows kann alternativ `.\start.ps1` verwendet werden. Das Script startet Docker Compose, wenn Docker verfügbar ist. Andernfalls startet es Backend und Frontend lokal und verwendet SQLite, wenn PostgreSQL auf Port `5432` nicht erreichbar ist.

## Lokale Entwicklung ohne Docker

### Backend

```
./.venv-crafthub/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
./.venv-crafthub/Scripts/python.exe -m uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000
```

Wenn die virtuelle Umgebung noch nicht existiert:

```
py -3.12 -m venv .venv-crafthub
./.venv-crafthub/Scripts/Activate.ps1
python -m pip install -r backend/requirements-dev.txt
```

### Frontend

```
cd frontend
npm install
npm run dev
```

Das Vite-Frontend ist dann unter [http://localhost:5173](http://localhost:5173) erreichbar. Die API-Adresse kann über `VITE_API_URL` gesetzt werden; standardmäßig verwendet das Frontend relative API-Pfade.

## Konfiguration

`.env.example` ist absichtlich nur eine Vorlage. Niemals echte Secrets in Git committen.

| Variable | Zweck |
| --- | --- |
| `APP_NAME` | Name der API-Anwendung |
| `ENVIRONMENT` | Umgebung, z. B. `development` oder `production` |
| `LOG_LEVEL` | Log-Level |
| `LOG_DIR` | Verzeichnis für strukturierte Logs |
| `STORAGE_DIR` | lokales Upload-Verzeichnis |
| `SECRET_KEY` | Signierung von Sessions; in Produktion zufällig und lang setzen |
| `DATABASE_URL` | PostgreSQL- oder SQLite-Verbindung |
| `REDIS_URL` | Redis-Verbindung |
| `ALLOWED_ORIGINS` | erlaubte Browser-Ursprünge, kommasepariert |
| `OWNER_EMAIL` | initiale Owner-E-Mail |
| `OWNER_PASSWORD` | initiales Owner-Passwort |
| `PUBLIC_DOMAIN` | Domain für Caddy und TLS |
| `WORKSPACE_RUNTIME_PROVIDER` | standardmäßig `disabled` |
| `WORKSPACE_RUNTIME_REQUIRE_ISOLATION` | Isolation für Workspaces erzwingen |
| `WORKSPACE_RUNTIME_WORKER_SECRET` | separates Secret für Runtime-Worker |
| `WORKSPACE_RUNTIME_GATEWAY_ORIGIN` | freigegebene Gateway-Herkunft |
| `WORKSPACE_RUNTIME_GATEWAY_READY` | Gateway-Bereitschaft |
| `WORKSPACE_RUNTIME_ALLOWED_HOSTS` | erlaubte interne Runtime-Hosts |

Der initiale Owner wird beim Start nur angelegt oder aktualisiert, wenn `OWNER_EMAIL` und `OWNER_PASSWORD` gesetzt sind. Nach dem ersten Start das Passwort nicht in einer Beispielkonfiguration belassen.

## Datenbank und Migrationen

CraftHub initialisiert die Tabellen beim Start additiv über `Base.metadata.create_all`. Für bestehende Datenbanken wird die Spalte `messages.attachment_file_id` für private Chat-Dateien beim Start nachgerüstet.

Versionierte Alembic-Dateien liegen unter `backend/alembic/versions/`:

- `0001_baseline`: bestehendes Schema als Migrationsbasis
- `0002_message_attachments`: Zuordnung von Dateien zu Chatnachrichten
- `0003_youth_protection`: Altersgruppen und Jugendschutzfelder
- `0004_parent_supervision`: Elternfreigaben und Elternzugriffe
- `0005_parent_accounts`: verknüpfte Elternkonten
- `0006_project_parent_review`: Elternfreigaben für Projekteinladungen
- `0007_case_insensitive_identity_indexes`: eindeutige E-Mail-Identität ohne Änderung der Originalschreibweise

Für kontrollierte Produktionsmigrationen:

```
./.venv-crafthub/Scripts/python.exe -m alembic -c backend/alembic.ini upgrade head
```

Bestehende Datenbanken, die vor Alembic angelegt wurden, müssen einmalig auf `0001_baseline` gestempelt werden. Vor produktiven Migrationen immer ein getestetes Backup erstellen.

## Tests und Checks

Backend-Tests:

```
./.venv-crafthub/Scripts/python.exe -m pytest -q
```

Frontend-Build:

```
cd frontend
npm run build
```

Zusätzliche schnelle Prüfungen:

```
git diff --check
docker compose config
```

## Wichtige API-Bereiche

Alle REST-Endpunkte verwenden den Präfix `/api/v1`.

- `/auth` — Registrierung, Verifizierung, Login, Logout, Passwort und Sessions
- `/dashboard` — Dashboard-Zusammenfassung
- `/conversations` — private Chats, Gruppen, Nachrichten, Chat-Anfragen und WebSockets
- `/conversations/{id}/attachments` — private Datei als Chatnachricht senden
- `/files` — persönliche Dateien und geschützte Downloads
- `/social` — Benutzer, Freunde und Blockierungen
- `/projects` — Projekte, Einladungen, Mitglieder und Projektdateien
- `/developer` — Fehlerberichte
- `/developer-center` — Profile, Skills, Aufgaben, Reviews und Berechtigungen
- `/workspaces` — Workspaces, Runtime-Gate und Gateway-Sessions
- `/notifications` — Benachrichtigungen
- `/security` — Sicherheitsübersicht, Checks und Audit
- `/health` — Health-Endpunkte
- `/api/v1/meta` — Release-Metadaten

Geschützte Daten werden serverseitig autorisiert. Eine im Frontend ausgeblendete Funktion ist keine Sicherheitsgrenze.

## Sicherheit und Produktionshinweise

Die lokale Docker-Konfiguration ist für Entwicklung und Pilotbetrieb gedacht. Vor einem öffentlichen Betrieb sind mindestens folgende Punkte erforderlich:

- echte, zufällige Secrets über Secret Manager setzen
- TLS und Domain konfigurieren
- SMTP für produktive E-Mail-Verifizierung anschließen
- MFA für Administratoren ergänzen
- persistenten und verschlüsselten Dateispeicher einrichten
- Malware-/Content-Scanning für Uploads einrichten
- Backups und getestete Wiederherstellung planen
- Datenbank und Redis nicht öffentlich veröffentlichen
- Rate-Limits, Monitoring und Restore-Tests prüfen
- Runtime-Provider und Sandbox unabhängig sicherheitstechnisch testen

In der aktuellen Compose-Datei werden PostgreSQL, Redis und Caddy persistent verwaltet. Der lokale Upload-Speicher des Backends sollte für einen produktiven Betrieb zusätzlich als persistent volume oder S3-kompatibler Speicher konfiguriert werden.

Weitere Hinweise:

- [Installation](docs/INSTALLATION.md)
- [Architektur und Roadmap](docs/ARCHITECTURE.md)
- [Öffentlicher Betrieb](docs/PUBLIC_DEPLOYMENT.md)
- [Workspace Runtime](docs/WORKSPACE_RUNTIME.md)
- [Migrationsgrundlage](backend/MIGRATIONS.md)

## Release v0.1.4

Der Release umfasst:

- ausgelagerte Admin-, Auth-Registrierungs- und Workspace-Lifecycle-Services
- transaktionssichere administrative Benutzerlöschung und Sessionverwaltung
- stabilisierte Elternkonto-Navigation über `#/parent` inklusive direktem React-Routenwechsel
- strukturierte Runtime-Worker-, Gateway- und Provisioning-Komponenten
- sichere Runtime-Handshake-, Lease-, Heartbeat- und WebSocket-v2-Prüfungen
- portable öffentliche Startskripte ohne fest codierte Benutzerpfade
- Frontend-Build ohne Vite-Modulwarnung und mit erfolgreichem Dependency-Audit
- vollständige lokale und öffentliche Smoke-Tests für Health, Auth, Dateien und WebSocket-v2

- serverseitige Origin- und Referer-Prüfung für zustandsverändernde HTTP-Anfragen
- zentrale HTTP-Sicherheitsheader und `Cache-Control: no-store` für API-Antworten
- sofortiger Session-Widerruf bei Kontosperrung und Rollenänderung
- Schutz des letzten aktiven Owner-Kontos
- erneute Berechtigungsprüfung bei jeder Aktion in WebSocket-v2-Verbindungen
- harte Session-Laufzeit von fünf Stunden auch für Workspace-Gateway-Zugriffe
- transaktionssichere Löschung von privaten Dateien und Chat-Anhängen
- grundlegende Prüfung von Binärsignaturen bei Uploads
- Schutz privater Projekte gegen unberechtigte Dateiverknüpfungen
- case-insensitive Datenbankindizes für Benutzer- und Elternkonto-E-Mails
- zentrale Core-Komponente für HTTP-Sicherheit
- zentrale, redigierte und auf 4.000 Zeichen begrenzte Audit-Details
- temporärer Test-Storage, damit Tests keine produktiven Dateien erzeugen
- vollständige Security-Regressionstests mit 56 Backend-Tests
- Docker-, Python-Compile-, Frontend-Build- und Migrationsprüfungen

- neue Messenger-Komposition mit eigener Chat-Arbeitsfläche
- Symbolaktionen für Bearbeiten, Anheften und Löschen
- zentralen Emoji-Picker und zusammengefasste Reaktionen
- private Dateiübertragung innerhalb einer Konversation
- geschützte Datei-Downloads für Chatmitglieder
- überarbeitete Chatliste, Nachrichtenblasen, Composer und Responsive-Layout
- Entwicklerbereich mit Übersicht, Bereichs-Tabs und kompaktem Review-Workflow
- neue additive Datenbankspalte für Nachrichtenanhänge
- Schutz gegen versehentliches Committen weiterer `.env`-Varianten
- Elternkonten mit geschütztem Elternlogin unter `/#/parent`
- Aufklappbare Elternkontoinformationen für Owner und Admin beim Kinderkonto
- Elternfreigabe für Kontakte zwischen 12–15-jährigen Konten und Erwachsenen
- vollständige Behandlung betreuter Kontakt- und Chat-Anfragen
- feste maximale Authentifizierungssession von fünf Stunden ohne gleitende Verlängerung
- serverseitige Ablehnung alter 30-Tage-Sessions einschließlich WebSocket-Prüfung
- Speicherung neuer E-Mail-Adressen in Originalschreibweise bei case-insensitivem Login
- Benutzername-only-Suche im öffentlichen Messenger
- Aufräumen verwaister, bereits genehmigter Registrierungsanfragen nach gelöschten Konten
- zusätzliche Alembic-Migrationen für Jugendschutz, Elternkonten und Projektfreigaben
- Release-Metadaten auf `0.1.4` synchronisiert

## Lizenz

Die Lizenzbedingungen stehen in der Datei `LICENSE`.
