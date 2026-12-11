# CraftHub Workspace Runtime

Die Control Plane startet selbst keinen Entwicklercode. Ein separater Runtime-Provider (zum Beispiel ein isolierter OpenVSCode-Worker) meldet seinen Zustand über die internen Runtime-Endpunkte. Ohne einen verifizierten Provider bleibt Code Studio deaktiviert; Docker allein wird nicht als ausreichende Isolationsgrenze akzeptiert.

## Runtime-Capability-Gate

`GET /api/v1/workspaces/runtime/capability` zeigt authentifizierten Nutzern ausschließlich den sicheren Bereitschaftszustand des Providers. Die Antwort enthält keine Geheimnisse. Die Standardkonfiguration ist `WORKSPACE_RUNTIME_PROVIDER=disabled` und `WORKSPACE_RUNTIME_REQUIRE_ISOLATION=true`.

Ein Provider darf erst `ready=true` melden, wenn ein authentifizierter Worker-Handshake, die konfigurierte Gateway-Grenze und die geforderte Isolation nachgewiesen sind. Eine bloße Docker-Installation oder ein erreichbarer IDE-Port reicht dafür nicht.

## Authentifizierung

Runtime-Callbacks verwenden keine dauerhafte `SECRET_KEY`-Ableitung mehr. Ein privater Worker benötigt ein separates `WORKSPACE_RUNTIME_WORKER_SECRET` (mindestens 32 Zeichen). Er fordert zuerst unter `POST /api/v1/workspaces/runtime/handshake/challenge` eine einmalige Challenge an und beantwortet sie unter `POST /api/v1/workspaces/runtime/handshake/verify` mit einer HMAC-Signatur.

Nach erfolgreicher Prüfung erhält der Worker eine kurzlebige Runtime-Session. Für interne Callbacks sendet er ausschließlich:

- `X-CraftHub-Runtime-Worker`
- `X-CraftHub-Runtime-Session`

Die Session wird nur gehasht gespeichert, kann ablaufen oder widerrufen werden und ist nicht für Browser-Nutzer bestimmt. Ohne Worker-Secret oder ohne freigeschalteten Provider antwortet der Handshake mit `503`; dadurch bleibt die Runtime sicher deaktiviert.

## Callback-Ablauf

1. Workspace bleibt zunächst `REQUESTED`.
2. Der berechtigte Manager stellt ihn auf `QUEUED`.
3. Der authentifizierte Worker ruft `POST /api/v1/workspaces/runtime/queue/claim` auf und erhält pro Workspace ein exklusives, kurzlebiges Lease-Token.
4. Nur mit diesem Lease-Token darf der Worker den eigenen Workspace auf `STARTING`, `RUNNING`, `IDLE`, `FAILED` oder `QUARANTINED` setzen.
5. Der Runtime-Provider ruft `POST /api/v1/workspaces/{id}/runtime` auf und meldet Provider, Status und die interne IDE-Adresse.
6. Erst danach darf der Workspace `RUNNING` oder `IDLE` sein.
7. Während des Betriebs sendet der Provider `POST /api/v1/workspaces/{id}/runtime/heartbeat` inklusive Lease-Token.
8. Zugriffstokens werden nur für `RUNNING` oder `IDLE` ausgestellt und bleiben an Benutzer, Workspace und CraftHub-Session gebunden.

## Sicherheitsgrenzen

- Kein Host-Docker-Socket und kein privilegierter Container.
- Kein direkter Zugriff aus einem Workspace auf die Control Plane.
- Keine vom Browser frei wählbare Runtime-URL.
- Der Provider muss die IDE hinter einer separaten, authentifizierten Gateway-Grenze betreiben.
- `workspace_url` darf nur vom signierten Runtime-Callback gesetzt werden und wird niemals an den Browser ausgeliefert.
- Der Browser erhält nur `gateway_path`; die Gateway-Bereitschaft bleibt bis zur echten Proxy-Implementierung `false`.
- Offensichtliche SSRF-Ziele wie `localhost`, Loopback, Link-Local und externe Hostnamen werden abgewiesen.

## Gateway-Proxy

Der Browser fordert unter `POST /api/v1/workspaces/{id}/gateway/session` eine kurzlebige, `HttpOnly`- und `Secure`-Cookie-Session an. Danach öffnet das Frontend ausschließlich `/workspace-gateway/{id}`. Caddy leitet diese Route an das Backend weiter; das Backend prüft Workspace, Nutzer-Session, Origin und Ablaufzeit, bevor HTTP- oder WebSocket-Verkehr an die serverseitig gespeicherte interne Runtime-Adresse weitergeleitet wird.

Hop-by-hop-Header, Browser-Cookies, Authorization-Header und interne Redirects werden nicht an die Runtime weitergegeben. Der Proxy akzeptiert keine beliebigen Ziel-URLs und begrenzt HTTP-Anfragen auf 16 MiB.
- Ein Callback ohne gültige Worker-Session wird abgewiesen; der frühere dauerhafte Callback-Token ist nicht mehr vorgesehen.

Ein produktiver Provider muss zusätzlich eine isolierte Runtime wie gVisor, Kata oder Firecracker verwenden. Solange kein solcher Provider registriert ist, bleibt Code Studio bewusst nicht erreichbar. Die lokale Docker-Installation ist daher aktuell nur Control-Plane-/Infrastruktur-Unterstützung und kein Freifahrtschein zum Ausführen fremden Entwicklercodes.

## Kostenloser lokaler Pilot auf Windows

Für den kostenlosen Pilotbetrieb wird ein separater Ubuntu-24.04-WSL2-Worker verwendet. Die interne Docker-Desktop-Distribution wird nicht als Runtime-Worker verwendet. In Ubuntu ist `runsc` aus dem signierten offiziellen gVisor-APT-Repository installiert und separat mit `runsc spec` geprüft.

Der Pilot bleibt zunächst deaktiviert, bis diese Reihenfolge abgeschlossen ist:

1. WSL-Integration für den Worker härten: keine Windows-Interop, keine automatischen `/mnt`-Host-Mounts und ein eigener nicht privilegierter Worker-Benutzer.
2. Einen separaten Containerdienst innerhalb dieser Distribution einrichten; kein Zugriff auf den Docker-Socket von Docker Desktop.
3. Einen minimalen Sandbox-Test mit CPU-, Speicher-, Prozess- und Netzwerkgrenzen ausführen.
4. Angriffsproben gegen Host-Dateien, Docker-Socket, CraftHub-Datenbank, Redis und fremde Workspaces ausführen.
5. Erst nach bestandenen Tests den authentifizierten Worker-Handshake mit CraftHub verbinden.

Die vorbereitete Ubuntu-Distribution verwendet dafür den Benutzer `crafthub-worker` (UID 999) mit eigenem Home-Verzeichnis. Worker-Befehle werden ausdrücklich mit `wsl -d Ubuntu-24.04 -u crafthub-worker` gestartet. Der Worker-Quellcode muss innerhalb von `/home/crafthub-worker` liegen; die deaktivierte Windows-Automount-Funktion stellt sicher, dass `/mnt/c` nicht als Host-Dateibaum verfügbar ist.

Bis dahin bleiben `WORKSPACE_RUNTIME_PROVIDER=disabled` und `Code Studio` gesperrt. WSL2 und gVisor sind kostenlos, ersetzen aber keine Prüfung: Die Runtime wird erst als bereit markiert, wenn die Isolation technisch nachgewiesen wurde.

## Worker-Agent

Der Control-Plane-Client liegt unter `backend/app/runtime/worker_agent.py`. Er verwendet ausschließlich die Python-Standardbibliothek, öffnet keine IDE und startet keinen Entwicklercode. Für einen späteren sicheren Start werden die Variablen nur in der Worker-Umgebung gesetzt, nicht im Browser:

Vor einem echten Start kann der Worker mit `--preflight` lokal prüfen, ob Docker erreichbar ist, der registrierte `runsc`-Runtime-Handler vorhanden ist, der Prozess nicht als `root` läuft und eine vorhandene WSL-Konfiguration Interop sowie Windows-Automounts deaktiviert. Dieser Check kontaktiert die Control Plane nicht und startet keinen Workspace. Erst ein erfolgreiches Preflight und die anschließende HMAC-Authentifizierung erlauben den normalen Worker-Betrieb.

```text
CRAFTHUB_CONTROL_PLANE_URL=https://dein-crafthub-gateway
CRAFTHUB_WORKER_ID=wsl-gvisor-01
CRAFTHUB_RUNTIME_PROVIDER=gvisor
CRAFTHUB_RUNTIME_WORKER_SECRET=<separates-geheimnis-mindestens-32-zeichen>
CRAFTHUB_CA_BUNDLE=/etc/crafthub/ca.pem
CRAFTHUB_LEASE_SECONDS=900
CRAFTHUB_MAX_WORKSPACES=1
CRAFTHUB_POLL_INTERVAL_SECONDS=15
```

Vor dem ersten Handshake prüft `python -m backend.app.runtime.worker_agent --preflight` lokal Docker und den registrierten `runsc`-Handler. Der Check startet keinen Workspace und benötigt keine Änderung an der CraftHub-`.env`.

`--handshake` authentifiziert den Worker ohne einen Workspace zu claimen. `--claim` reserviert Workspaces und gibt die Leases nur aus. `--provision` provisioniert einmalig. `--serve` pollt die Queue dauerhaft, erneuert aktive Leases per Heartbeat und entfernt beim sauberen Beenden die eigenen IDE-/Gateway-Container. Erst wenn IDE und Relay laufen, wird `RUNNING` gemeldet; bei Fehlern werden die eigenen Container entfernt und `FAILED` gemeldet. Ein automatisches Claiming ohne Provisioner ist absichtlich nicht implementiert.

## gVisor-Provisioner

Die sicheren Startparameter liegen in `backend/app/runtime/provisioner.py`. Der Pilot-Provisioner akzeptiert ausschließlich `alpine:3.20`, startet mit `--runtime=runsc`, deaktiviert Netzwerk, entfernt alle Linux-Capabilities, setzt `no-new-privileges`, verwendet UID 65532 und begrenzt CPU, RAM, Prozesse und ein flüchtiges `tmpfs`-Workspace-Dateisystem. Es gibt keine Host-Mounts und keinen Docker-Socket.

Für Code Studio wird die IDE nicht direkt veröffentlicht. Der OpenVSCode-Container läuft mit `runsc` ausschließlich im internen Netzwerk `crafthub-runtime` und erhält keinen Host-Port. Ein separat gestarteter, von CraftHub erzeugter Caddy-Sidecar hängt zusätzlich im verwalteten Netzwerk `crafthub-gateway`, veröffentlicht nur einen zufälligen Port auf `127.0.0.1` und leitet ausschließlich an den geprüften IDE-Container weiter. Der Sidecar verwendet ein token-geschütztes OpenVSCode-Startkommando, ist read-only, verliert alle Capabilities und erhält `no-new-privileges`.

Die interne IDE-Adresse wird nur zwischen Worker und Control Plane verwendet. Browser erhalten weiterhin ausschließlich den CraftHub-Gateway-Pfad; der Backend-Proxy prüft Session, Origin, Ablauf und Workspace-Berechtigung vor HTTP- und WebSocket-Weiterleitung.

Das Workspace-Dateisystem ist im Pilot absichtlich flüchtig. Persistente Projekt-Snapshots werden erst in einem separaten, quota-geschützten Storage-Schritt ergänzt; dadurch wird kein unkontrollierter Host-Speicher in die Sandbox gegeben.
