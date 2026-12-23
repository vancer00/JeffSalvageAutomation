<#
.SYNOPSIS
    Resilient auto-restart supervisor / watchdog for the stateless LAN RTX 4080 inference worker (#81).
    - Prevents duplicate supervisor instances via named mutex
    - Auto-restarts uvicorn (and ollama serve if stopped) with exponential backoff
    - Appends stderr non-destructively to worker-errors.log with rotation (.log.1 / .log.2)
    - Records PII-free worker_exit and worker_restart events to server-YYYY-MM-DD.jsonl
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$WorkerDir = Join-Path $RepoRoot "inference-worker"
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot ".env"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment not found at $PythonExe. Run scripts\setup-4080-worker.ps1 first."
}

function Import-WorkerDotEnv {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return }
    Get-Content $Path | ForEach-Object {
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
        if ($key) {
            [Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
}

function Resolve-LogDir {
    if ($env:WORKER_LOG_DIR) { return $env:WORKER_LOG_DIR }
    if ($env:LOCALAPPDATA) { return Join-Path $env:LOCALAPPDATA "JeffAutomationServer\logs" }
    return Join-Path $HOME ".jeff_automation_server\logs"
}

function Rotate-ErrorLogIfNeeded {
    param([string]$Path, [int64]$MaxBytes = 2097152)
    try {
        if ((Test-Path $Path) -and ((Get-Item $Path).Length -gt $MaxBytes)) {
            $bak1 = "$Path.1"
            $bak2 = "$Path.2"
            if (Test-Path $bak2) { Remove-Item -Path $bak2 -Force -ErrorAction SilentlyContinue }
            if (Test-Path $bak1) { Move-Item -Path $bak1 -Destination $bak2 -Force -ErrorAction SilentlyContinue }
            Move-Item -Path $Path -Destination $bak1 -Force -ErrorAction SilentlyContinue
        }
    } catch {
        # Best effort log rotation
    }
}

function Append-ErrorLogBlock {
    param([string]$DestLog, [string]$Header, [string]$ChunkPath = "")
    try {
        Rotate-ErrorLogIfNeeded -Path $DestLog
        $sb = New-Object System.Text.StringBuilder
        [void]$sb.AppendLine($Header)
        if ($ChunkPath -and (Test-Path $ChunkPath)) {
            $chunk = [System.IO.File]::ReadAllText($ChunkPath)
            if ($chunk -and $chunk.Trim()) {
                [void]$sb.AppendLine($chunk.TrimEnd())
            }
        }
        [System.IO.File]::AppendAllText($DestLog, $sb.ToString(), $Utf8NoBom)
    } catch {
        # Never crash supervisor on disk logging error
    }
}

function Write-ServerLifecycleEvent {
    param(
        [string]$LogDir,
        [string]$EventName,
        [Nullable[int]]$ExitCode = $null,
        [Nullable[int]]$RestartDelayS = $null,
        [string]$Reason = "",
        [Nullable[bool]]$OllamaReachable = $null
    )
    $rawEnabled = if ($env:WORKER_PAGE_LOG_ENABLED) { $env:WORKER_PAGE_LOG_ENABLED.Trim().ToLowerInvariant() } else { "" }
    if ($rawEnabled -in @("0", "false", "no", "off")) { return }
    try {
        New-Item -ItemType Directory -Force $LogDir | Out-Null
        $now = [DateTimeOffset]::Now
        $dayStr = $now.ToString("yyyy-MM-dd")
        $path = Join-Path $LogDir "server-$dayStr.jsonl"
        $obj = [ordered]@{
            timestamp = $now.ToString("yyyy-MM-ddTHH:mm:sszzz")
            event     = $EventName
        }
        if ($null -ne $ExitCode) { $obj["exit_code"] = [int]$ExitCode }
        if ($null -ne $RestartDelayS) { $obj["restart_delay_s"] = [Math]::Max(0, [int]$RestartDelayS) }
        if ($Reason) { $obj["reason"] = $Reason.Substring(0, [Math]::Min(80, $Reason.Length)) }
        if ($null -ne $OllamaReachable) { $obj["ollama_reachable"] = [bool]$OllamaReachable }
        $line = ($obj | ConvertTo-Json -Compress) + "`n"
        [System.IO.File]::AppendAllText($path, $line, $Utf8NoBom)
    } catch {
        # Never crash supervisor on event logging error
    }
}

function Find-OllamaExe {
    $candidate = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $candidate) { return $candidate }
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Ensure-OllamaRunning {
    param([string]$LogDir, [string]$ErrLog, [switch]$LogRestart)
    $ollamaExe = Find-OllamaExe
    if (-not $ollamaExe) { return }
    if (Get-Process -Name "ollama" -ErrorAction SilentlyContinue) { return }
    try {
        Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden | Out-Null
        Start-Sleep -Seconds 2
        if ($LogRestart) {
            $ts = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
            Append-ErrorLogBlock -DestLog $ErrLog -Header "[$ts] Supervisor restarted ollama serve."
            Write-ServerLifecycleEvent -LogDir $LogDir -EventName "ollama_status_change" -OllamaReachable $true -Reason "supervisor_restarted_ollama"
        }
    } catch {
        $ts = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
        Append-ErrorLogBlock -DestLog $ErrLog -Header "[$ts] Supervisor failed to start ollama serve: $($_.Exception.Message)"
    }
}

# Acquire single-instance supervisor mutex so Scheduled Task + manual launches never collide
$createdNew = $false
$mutex = $null
try {
    $mutex = New-Object System.Threading.Mutex($true, "Global\JeffAutomation_4080_Supervisor", [ref]$createdNew)
} catch {
    $mutex = New-Object System.Threading.Mutex($true, "Local\JeffAutomation_4080_Supervisor", [ref]$createdNew)
}
if (-not $createdNew) {
    $mutex.Dispose()
    exit 0
}

Import-WorkerDotEnv -Path $EnvFile
$LogDir = Resolve-LogDir
New-Item -ItemType Directory -Force $LogDir | Out-Null
$ErrLog = Join-Path $LogDir "worker-errors.log"
$RunErrLog = Join-Path $LogDir "worker-stderr-current.log"
$PidFile = Join-Path $LogDir "worker-supervisor.pid"
$StopSignal = Join-Path $LogDir "worker-stop.signal"

try {
    # Flush any unmerged stderr leftover from a prior hard kill / power loss
    if ((Test-Path $RunErrLog) -and ((Get-Item $RunErrLog).Length -gt 0)) {
        $ts = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
        Append-ErrorLogBlock -DestLog $ErrLog -Header "[$ts] === Recovered stderr from previous worker run ===" -ChunkPath $RunErrLog
        Remove-Item -Path $RunErrLog -Force -ErrorAction SilentlyContinue
    }

    if (Test-Path $StopSignal) {
        Remove-Item -Path $StopSignal -Force -ErrorAction SilentlyContinue
    }
    [System.IO.File]::WriteAllText($PidFile, [string]$PID, $Utf8NoBom)

    $env:PYTHONPATH = "$RepoRoot;$WorkerDir"
    $BackoffSteps = @(2, 5, 15, 30)
    $attempt = 0

    while ($true) {
        if (Test-Path $StopSignal) {
            Remove-Item -Path $StopSignal -Force -ErrorAction SilentlyContinue
            break
        }

        Import-WorkerDotEnv -Path $EnvFile
        if (-not $env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE = "10m" }
        if (-not $env:OLLAMA_NUM_PARALLEL) { $env:OLLAMA_NUM_PARALLEL = "2" }
        if (-not $env:OLLAMA_MAX_LOADED_MODELS) { $env:OLLAMA_MAX_LOADED_MODELS = "2" }
        if (-not $env:OLLAMA_FLASH_ATTENTION) { $env:OLLAMA_FLASH_ATTENTION = "1" }
        if (-not $env:OLLAMA_KV_CACHE_TYPE) { $env:OLLAMA_KV_CACHE_TYPE = "q8_0" }
        if (-not $env:WORKER_HOST) { $env:WORKER_HOST = "0.0.0.0" }
        if (-not $env:WORKER_PORT) { $env:WORKER_PORT = "47822" }

        Ensure-OllamaRunning -LogDir $LogDir -ErrLog $ErrLog

        if (Test-Path $RunErrLog) {
            Remove-Item -Path $RunErrLog -Force -ErrorAction SilentlyContinue
        }

        $startTime = Get-Date
        $startTs = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
        Append-ErrorLogBlock -DestLog $ErrLog -Header "[$startTs] Starting uvicorn worker on $($env:WORKER_HOST):$($env:WORKER_PORT) (attempt=$($attempt + 1))"

        $ErrorActionPreference = "Continue"
        $proc = $null
        try {
            $proc = Start-Process -FilePath $PythonExe `
                -ArgumentList @(
                    "-m", "uvicorn", "app.main:app",
                    "--host", $env:WORKER_HOST,
                    "--port", $env:WORKER_PORT,
                    "--no-access-log",
                    "--log-level", "warning"
                ) `
                -WorkingDirectory $WorkerDir `
                -NoNewWindow -PassThru `
                -RedirectStandardError $RunErrLog

            # Poll while alive so stop signal and Ollama crashes are caught quickly
            while ($proc -and -not $proc.HasExited) {
                if (Test-Path $StopSignal) {
                    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
                    $proc.WaitForExit(3000) | Out-Null
                    break
                }
                Ensure-OllamaRunning -LogDir $LogDir -ErrLog $ErrLog -LogRestart
                Start-Sleep -Seconds 2
            }
        } catch {
            $errTs = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
            Append-ErrorLogBlock -DestLog $ErrLog -Header "[$errTs] Supervisor launch error: $($_.Exception.Message)"
        }

        $exitCode = if ($proc -and $proc.HasExited -and $null -ne $proc.ExitCode) { [int]$proc.ExitCode } else { -1 }
        $uptimeS = [int][Math]::Round(((Get-Date) - $startTime).TotalSeconds)
        $exitTs = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
        Append-ErrorLogBlock -DestLog $ErrLog -Header "[$exitTs] Worker exited (exit_code=$exitCode, uptime_s=$uptimeS)" -ChunkPath $RunErrLog
        Remove-Item -Path $RunErrLog -Force -ErrorAction SilentlyContinue

        if (Test-Path $StopSignal) {
            Remove-Item -Path $StopSignal -Force -ErrorAction SilentlyContinue
            Write-ServerLifecycleEvent -LogDir $LogDir -EventName "worker_exit" -ExitCode $exitCode -Reason "stop_requested"
            break
        }

        if ($uptimeS -ge 60) {
            $attempt = 0
        }
        $delayIdx = [Math]::Min($attempt, $BackoffSteps.Count - 1)
        $delayS = $BackoffSteps[$delayIdx]
        $attempt += 1

        $exitReason = if ($exitCode -eq 0) { "clean_exit_watchdog_restart" } else { "unexpected_exit" }
        Write-ServerLifecycleEvent -LogDir $LogDir -EventName "worker_exit" -ExitCode $exitCode -Reason $exitReason
        Write-ServerLifecycleEvent -LogDir $LogDir -EventName "worker_restart" -ExitCode $exitCode -RestartDelayS $delayS -Reason "watchdog_backoff"

        for ($w = 0; $w -lt $delayS; $w++) {
            if (Test-Path $StopSignal) { break }
            Start-Sleep -Seconds 1
        }
    }
} finally {
    if (Test-Path $PidFile) {
        try {
            $recorded = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
            if ($recorded -eq [string]$PID) {
                Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
            }
        } catch {
            # Ignore cleanup error
        }
    }
    try {
        $mutex.ReleaseMutex()
    } catch {
        # Ignore if already released
    }
    $mutex.Dispose()
}
exit 0
