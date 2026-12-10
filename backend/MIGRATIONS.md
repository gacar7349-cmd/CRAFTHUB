# CraftHub-Datenbankmigrationen

CraftHub besitzt jetzt eine Alembic-Migrationsgrundlage. Der aktuelle
Entwicklungsstart bleibt unverändert und legt additive Tabellen weiterhin
über `init_db()` an. Dadurch wird beim Einführen der Migrationen keine
bestehende Datenbank automatisch verändert.

## Bestehende Datenbank übernehmen

Vor der ersten produktiven Migration muss die vorhandene Datenbank einmal
als Baseline markiert werden:

```powershell
cd C:\path\to\CRAFTHUB
\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini stamp 0001_baseline
```

Dieser Befehl schreibt nur die Alembic-Versionsmarkierung. Er löscht keine
Tabellen und ändert keine Benutzerkonten. Vorher ist trotzdem ein Backup der
Datenbank erforderlich.

## Neue Migration erstellen

Nach einer absichtlichen Modeländerung:

```powershell
\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini revision --autogenerate -m "beschreibung"
\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
```

Jede automatisch erzeugte Migration muss vor `upgrade head` manuell geprüft
werden. Besonders `drop_table`, `drop_column` und Änderungen an
Benutzer-/Projektbeziehungen benötigen eine ausdrückliche Freigabe.
