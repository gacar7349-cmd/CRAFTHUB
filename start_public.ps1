$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

$docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
$compose = (Get-Command docker-compose -ErrorAction SilentlyContinue).Source
if (-not $docker) {
    $dockerCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker.exe"),
        (Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker.exe")
    )
    $docker = $dockerCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $compose) {
    $composeCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker-compose.exe"),
        (Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker-compose.exe")
    )
    $compose = $composeCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
$userProfile = [Environment]::GetFolderPath("UserProfile")
$cloudflaredCandidates = @(
    (Join-Path $userProfile "Downloads\cloudflared-windows-amd64.exe"),
    (Join-Path $userProfile "cloudflared-windows-amd64.exe")
)
$cloudflared = $cloudflaredCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1

if (-not $docker -and -not $compose) { throw "Docker oder docker-compose.exe wurde nicht gefunden." }
if (-not $cloudflared) { throw "cloudflared-windows-amd64.exe wurde nicht im Benutzerprofil gefunden." }

Write-Host "Starte CraftHub mit Backend, Frontend, Caddy, PostgreSQL und Redis..." -ForegroundColor Cyan
if ($docker) {
    & $docker compose up -d --build
} else {
    & $compose up -d --build
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$healthy = $false
for ($attempt = 1; $attempt -le 30; $attempt++) {
    try {
        $health = Invoke-RestMethod "http://127.0.0.1/health/live" -TimeoutSec 3
        if ($health.status -eq "ok") { $healthy = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}
if (-not $healthy) { throw "CraftHub wurde gestartet, aber der Health-Check antwortet nicht." }

Write-Host "CraftHub ist lokal bereit. Starte jetzt den öffentlichen Cloudflare-Tunnel..." -ForegroundColor Green
$existingTunnel = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq $cloudflared }
if ($existingTunnel) {
    Write-Host "Cloudflared läuft bereits; es wird kein zweiter Tunnel gestartet." -ForegroundColor Yellow
} else {
    $tunnelCommand = "Set-Location '$projectRoot'; & '$cloudflared' tunnel --url http://127.0.0.1:80 --loglevel info"
    Start-Process powershell -ArgumentList @("-NoExit", "-Command", $tunnelCommand)
    Write-Host "Die öffentliche trycloudflare.com-Adresse erscheint im neuen Cloudflared-Fenster." -ForegroundColor Green
}
