<#
.SYNOPSIS
    One-click launcher/restarter for the JeffAutomation 4080 Inference Server.
    Stops any running worker on port 47822, launches a fresh background worker,
    verifies http://127.0.0.1:47822/health, and auto-closes on success.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$StartScript = Join-Path $PSScriptRoot "start-4080-worker.ps1"
$Port = 47822

Write-Host ""
Write-Host "=== JeffAutomation 4080 Server Launcher ===" -ForegroundColor Cyan

# 1. Stop any existing worker process cleanly so code/prompt updates take effect
Write-Host "[1/3] Stopping any existing worker on port $Port..."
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

# 2. Launch worker silently in the background (detached so closing this window keeps it alive)
Write-Host "[2/3] Starting background inference worker..."
Start-Process -FilePath "powershell.exe" `
    -ArgumentList @("-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "RemoteSigned", "-File", $StartScript) `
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
    $lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } |
        Select-Object -First 1).IPAddress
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
