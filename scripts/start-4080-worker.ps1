<#
.SYNOPSIS
    Starts the stateless LAN RTX 4080 inference worker silently (no PII access logs).
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$WorkerDir = Join-Path $RepoRoot "inference-worker"
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment not found at $PythonExe. Run scripts\setup-4080-worker.ps1 first."
}

# Load .env variables into process environment
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]*?)\s*=\s*(.*)\s*$') {
            [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], "Process")
        }
    }
}

if (-not $env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE = "10m" }
if (-not $env:OLLAMA_NUM_PARALLEL) { $env:OLLAMA_NUM_PARALLEL = "2" }
if (-not $env:OLLAMA_FLASH_ATTENTION) { $env:OLLAMA_FLASH_ATTENTION = "1" }
if (-not $env:OLLAMA_KV_CACHE_TYPE) { $env:OLLAMA_KV_CACHE_TYPE = "q8_0" }
if (-not $env:WORKER_HOST) { $env:WORKER_HOST = "0.0.0.0" }
if (-not $env:WORKER_PORT) { $env:WORKER_PORT = "47822" }

# Ensure Ollama server is running locally (auto-unloads VRAM after OLLAMA_KEEP_ALIVE)
$OllamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if ((Test-Path $OllamaExe) -and -not (Get-Process -Name "ollama" -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

$LogDir = $env:WORKER_LOG_DIR
if (-not $LogDir) {
    if ($env:LOCALAPPDATA) {
        $LogDir = Join-Path $env:LOCALAPPDATA "JeffAutomationServer\logs"
    } else {
        $LogDir = Join-Path $HOME ".jeff_automation_server\logs"
    }
}
New-Item -ItemType Directory -Force $LogDir | Out-Null
$ErrLog = Join-Path $LogDir "worker-errors.log"
if ((Test-Path $ErrLog) -and ((Get-Item $ErrLog).Length -gt 2MB)) {
    Move-Item -Path $ErrLog -Destination "$ErrLog.1" -Force -ErrorAction SilentlyContinue
}

$env:PYTHONPATH = "$RepoRoot;$WorkerDir"
Set-Location $WorkerDir
& $PythonExe -m uvicorn app.main:app --host $env:WORKER_HOST --port $env:WORKER_PORT --no-access-log --log-level warning 2>> $ErrLog
