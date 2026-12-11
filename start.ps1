$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

$docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
$dockerCompose = (Get-Command docker-compose -ErrorAction SilentlyContinue).Source
if (-not $docker) {
    $dockerCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker.exe"),
        (Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker.exe")
    )
    $docker = $dockerCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $dockerCompose) {
    $composeCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker-compose.exe"),
        (Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker-compose.exe")
    )
    $dockerCompose = $composeCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}

if ($docker) {
    Write-Host "Starte CraftHub mit Docker Compose..." -ForegroundColor Cyan
    & $docker compose up --build
    exit $LASTEXITCODE
}
if ($dockerCompose) {
    Write-Host "Starte CraftHub mit docker-compose.exe..." -ForegroundColor Cyan
    & $dockerCompose up --build
    exit $LASTEXITCODE
}

Write-Host "Docker wurde nicht gefunden. Starte Backend und Frontend lokal..." -ForegroundColor Yellow
$python = Join-Path $projectRoot ".venv-crafthub\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = Join-Path $projectRoot ".venv\Scripts\python.exe" }
if (-not (Test-Path $python)) { throw "Keine Python-Umgebung gefunden. Erwartet .venv-crafthub oder .venv." }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "npm wurde nicht gefunden." }

$postgresReady = Test-NetConnection -ComputerName 127.0.0.1 -Port 5432 -InformationLevel Quiet -WarningAction SilentlyContinue
 $backendListening = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue
 $frontendListening = Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction SilentlyContinue

if ($backendListening) {
    Write-Host "Backend läuft bereits auf http://localhost:8000. Kein zweiter Start." -ForegroundColor Yellow
} else {
    if ($postgresReady) {
        $backendCommand = "Set-Location '$projectRoot'; & '$python' -m uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000"
    } else {
        Write-Host "PostgreSQL nicht erreichbar. Verwende ausdrücklich die lokale SQLite-Testdatenbank crafthub.local.db." -ForegroundColor Yellow
        $backendCommand = "Set-Location '$projectRoot'; `$env:DATABASE_URL='sqlite:///./crafthub.local.db'; & '$python' -m uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000"
    }
    Start-Process powershell -ArgumentList @("-NoExit", "-Command", $backendCommand)
}

if ($frontendListening) {
    Write-Host "Frontend läuft bereits auf http://localhost:5173. Kein zweiter Start." -ForegroundColor Yellow
} else {
    Start-Process powershell -ArgumentList @("-NoExit", "-Command", "Set-Location '$projectRoot\frontend'; npm run dev")
}
Start-Process "http://localhost:5173"
Write-Host "CraftHub läuft: http://localhost:5173" -ForegroundColor Green
