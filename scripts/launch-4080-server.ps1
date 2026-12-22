<#
.SYNOPSIS
    One-click launcher/restarter for the JeffAutomation 4080 Inference Server (#81).
    Stops any running supervisor/worker cleanly, restarts under Scheduled Task supervision
    ('JeffAutomation-4080-Worker') when registered (or direct watchdog fallback),
    verifies http://127.0.0.1:<port>/health, and auto-closes.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$StartScript = Join-Path $PSScriptRoot "start-4080-worker.ps1"
$TaskName = "JeffAutomation-4080-Worker"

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
$LogDir = $env:WORKER_LOG_DIR
if (-not $LogDir) {
    if ($env:LOCALAPPDATA) {
        $LogDir = Join-Path $env:LOCALAPPDATA "JeffAutomationServer\logs"
    } else {
        $LogDir = Join-Path $HOME ".jeff_automation_server\logs"
    }
}
New-Item -ItemType Directory -Force $LogDir | Out-Null
$PidFile = Join-Path $LogDir "worker-supervisor.pid"
$StopSignal = Join-Path $LogDir "worker-stop.signal"

Write-Host ""
Write-Host "=== JeffAutomation 4080 Server Launcher ===" -ForegroundColor Cyan

# 1. Gracefully signal any running watchdog/supervisor and stop stale processes
Write-Host "[1/3] Stopping any existing worker/supervisor on port $Port..."
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
try {
    [System.IO.File]::WriteAllText($StopSignal, "stop", $Utf8NoBom)
} catch {
    # Best effort stop signal
}

$taskExists = $false
try {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        $taskExists = $true
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
} catch {
    $taskExists = $false
}

# Wait briefly for supervisor PID to exit cleanly after stop signal
if (Test-Path $PidFile) {
    try {
        $supPidText = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
        if ($supPidText -match '^\d+$') {
            $supPid = [int]$supPidText
            $deadline = (Get-Date).AddSeconds(3)
            while ((Get-Date) -lt $deadline) {
                if (-not (Get-Process -Id $supPid -ErrorAction SilentlyContinue)) { break }
                Start-Sleep -Milliseconds 200
            }
            if (Get-Process -Id $supPid -ErrorAction SilentlyContinue) {
                Stop-Process -Id $supPid -Force -ErrorAction SilentlyContinue
            }
        }
    } catch {
        # Ignore if already exited
    }
}

try {
    $existing = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            ($_.CommandLine -like "*uvicorn*" -and $_.CommandLine -like "*$Port*") -or
            ($_.CommandLine -like "*start-4080-worker.ps1*")
        }
    foreach ($proc in $existing) {
        if ($proc.ProcessId -ne $PID) {
            Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
} catch {
    # Ignore if process already exited
}
Start-Sleep -Milliseconds 500
if (Test-Path $StopSignal) {
    Remove-Item -Path $StopSignal -Force -ErrorAction SilentlyContinue
}

# 2. Restart under Scheduled Task supervision when available (direct watchdog fallback)
$launchMode = "Direct Watchdog"
if ($taskExists) {
    Write-Host "[2/3] Starting supervised Scheduled Task '$TaskName'..."
    try {
        Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop
        $launchMode = "Scheduled Task ($TaskName)"
    } catch {
        Write-Warning "Could not start Scheduled Task '$TaskName' ($($_.Exception.Message)); falling back to direct watchdog."
        $quotedStart = "`"$StartScript`""
        Start-Process -FilePath "powershell.exe" `
            -ArgumentList @("-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "RemoteSigned", "-File", $quotedStart) `
            -WorkingDirectory $RepoRoot `
            -WindowStyle Hidden
    }
} else {
    Write-Host "[2/3] Starting supervised background watchdog (task not registered)..."
    $quotedStart = "`"$StartScript`""
    Start-Process -FilePath "powershell.exe" `
        -ArgumentList @("-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "RemoteSigned", "-File", $quotedStart) `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden
}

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
    Write-Host ""
    Write-Host "  SERVER ONLINE!" -ForegroundColor Green
    Write-Host "  Mode    : $launchMode" -ForegroundColor Gray
    if ($lanIp) {
        Write-Host "  LAN URL : http://${lanIp}:$Port" -ForegroundColor Green
    }
    Write-Host "  Monitor : http://127.0.0.1:$Port/monitor" -ForegroundColor Cyan
    Write-Host "  Logs    : $LogDir" -ForegroundColor Gray
    Write-Host "  Ollama  : $(if ($ollamaOk) { 'Ready' } else { 'Warming up / check Ollama' })" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "Closing in 3 seconds (server continues running under watchdog supervision)..."
    Start-Sleep -Seconds 3
    exit 0
} else {
    Write-Host ""
    Write-Host "ERROR: Server did not respond on http://127.0.0.1:$Port/health within 15 seconds." -ForegroundColor Red
    Write-Host "Check $LogDir\worker-errors.log and scripts\setup-4080-worker.ps1." -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
}
