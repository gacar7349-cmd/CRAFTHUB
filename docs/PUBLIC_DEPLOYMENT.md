# Öffentlicher Zugang

Die Anwendung kann öffentlich erreichbar werden, sobald ein VPS/Root-Server, eine Domain und DNS-Zugriff vorhanden sind. Eine lokale Anwendung kann nicht automatisch weltweit erreichbar werden.

## Voraussetzungen

1. VPS mit Docker und Docker Compose.
2. Domain, zum Beispiel `crafthub.example.com`.
3. DNS: `A`-Record der Domain auf die öffentliche IPv4-Adresse des VPS.
4. Firewall: TCP 80 und 443 öffnen; PostgreSQL und Redis nicht öffentlich öffnen.

## Konfiguration

In `.env` setzen:

```env
PUBLIC_DOMAIN=crafthub.example.com
SECRET_KEY=ein-langer-zufaelliger-geheimer-wert
OWNER_EMAIL=deine-owner-email@example.com
OWNER_PASSWORD=ein-starkes-owner-passwort
```

Die Werte `DATABASE_URL` und `REDIS_URL` bleiben für Docker auf den internen Servicenamen eingestellt. Caddy übernimmt automatisch TLS-Zertifikate, sobald die Domain auf den Server zeigt und Port 80/443 erreichbar ist.

## Start auf dem VPS

```bash
git clone DEIN-REPOSITORY crafthub
cd crafthub
docker compose up -d --build
docker compose ps
docker compose logs -f caddy
```

Danach ist die Website unter `https://crafthub.example.com` erreichbar. Der Backend-Port 8000, PostgreSQL-Port 5432 und Redis-Port 6379 werden nicht nach außen veröffentlicht.

## Sicherheit

Vor dem öffentlichen Betrieb: echte Secrets setzen, Owner-Passwort ändern, Backups einrichten, SMTP für E-Mail-Verifizierung konfigurieren und die Firewall prüfen. Die Registrierung bleibt geschlossen: Neue Accounts werden erst nach E-Mail-Verifizierung und Owner/Admin-Freigabe aktiv.
