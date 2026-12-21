<#
.SYNOPSIS
    One-click launcher/restarter for the JeffAutomation 4080 Inference Server.
    Stops any Scheduled Task / running worker on WORKER_PORT, launches a fresh
    background worker, verifies http://127.0.0.1:<port>/health, and auto-closes.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$StartScript = Join-Path $PSScriptRoot "start-4080-worker.ps1"

# Load .env cleanly so custom WORKER_PORT / WORKER_LOG_DIR are honored
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#")) { return }
        $idx = $line.IndexOf("=")
        if ($idx -lt 1) { return }
        $key = $line.Substring(0, $idx).Trim()
        $val = $line.Substring($idx + 1).Trim()
        if (($val.StartsWith('"') -and $val.EndsWith('"') -and $val.Length -ge 2) -or
            ($val.StartsWith("'") -and $val.EndsWith("'") -and $val.Length -ge 2)) {
            $val = $val.Substring(1, $val.Length - 2)
        } else {
            $hashIdx = $val.IndexOf(" #")
            if ($hashIdx -ge 0) { $val = $val.Substring(0, $hashIdx).Trim() }
        }
        if ($key -and -not [Environment]::GetEnvironmentVariable($key, "Process")) {
            [Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
}

$Port = if ($env:WORKER_PORT) { [int]$env:WORKER_PORT } else { 47822 }

Write-Host ""
Write-Host "=== JeffAutomation 4080 Server Launcher ===" -ForegroundColor Cyan

# 1. Stop Scheduled Task (prevents auto-restart collision) and any existing worker process
Write-Host "[1/3] Stopping any existing worker on port $Port..."
try {
    Stop-ScheduledTask -TaskName "JeffAutomation-4080-Worker" -ErrorAction SilentlyContinue
} catch {
    # Ignore if Scheduled Task is not registered
}
try {
    $existing = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*uvicorn*" -and $_.CommandLine -like "*$Port*" }
    foreach ($proc in $existing) {
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
} catch {
    # Ignore if process already exited
}
Start-Sleep -Milliseconds 600

# 2. Launch worker silently in the background (properly quoted for paths containing spaces)
Write-Host "[2/3] Starting background inference worker..."
$quotedStart = "`"$StartScript`""
Start-Process -FilePath "powershell.exe" `
    -ArgumentList @("-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "RemoteSigned", "-File", $quotedStart) `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden

# 3. Poll /health until ready
Write-Host "[3/3] Waiting for server health check on http://127.0.0.1:$Port/health..."
$healthy = $false
$ollamaOk = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2 -ErrorAction Stop
        if ($resp.status -eq "ok" -or $resp.status -eq "degraded") {
            $healthy = $true
            $ollamaOk = [bool]$resp.ollama_reachable
            break
        }
    } catch {
        # Still starting up
    }
}

if ($healthy) {
    $lanIp = $null
    try {
        $physNics = Get-NetAdapter -ErrorAction SilentlyContinue |
            Where-Object { $_.Status -eq "Up" -and $_.HardwareInterface -eq $true }
        foreach ($nic in $physNics) {
            $candidate = (Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
                Select-Object -First 1).IPAddress
            if ($candidate) {
                $lanIp = $candidate
                break
            }
        }
    } catch {
        $lanIp = $null
    }
    $logDir = $env:WORKER_LOG_DIR
    if (-not $logDir) {
        $logDir = Join-Path $env:LOCALAPPDATA "JeffAutomationServer\logs"
    }
    Write-Host ""
    Write-Host "  SERVER ONLINE!" -ForegroundColor Green
    if ($lanIp) {
        Write-Host "  LAN URL : http://${lanIp}:$Port" -ForegroundColor Green
    }
    Write-Host "  Monitor : http://127.0.0.1:$Port/monitor" -ForegroundColor Cyan
    Write-Host "  Logs    : $logDir" -ForegroundColor Gray
    Write-Host "  Ollama  : $(if ($ollamaOk) { 'Ready' } else { 'Warming up / check Ollama' })" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "Closing in 3 seconds (server continues running in the background)..."
    Start-Sleep -Seconds 3
    exit 0
} else {
    Write-Host ""
    Write-Host "ERROR: Server did not respond on http://127.0.0.1:$Port/health within 15 seconds." -ForegroundColor Red
    Write-Host "Check that .venv and Ollama are installed (see scripts\setup-4080-worker.ps1)." -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
}
