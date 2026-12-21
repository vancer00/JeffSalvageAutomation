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

# Load .env variables cleanly (trim whitespace, unquote matching quotes, strip inline comments)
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
        if ($key) {
            [Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
}

if (-not $env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE = "10m" }
if (-not $env:OLLAMA_NUM_PARALLEL) { $env:OLLAMA_NUM_PARALLEL = "2" }
if (-not $env:OLLAMA_FLASH_ATTENTION) { $env:OLLAMA_FLASH_ATTENTION = "1" }
if (-not $env:OLLAMA_KV_CACHE_TYPE) { $env:OLLAMA_KV_CACHE_TYPE = "q8_0" }
if (-not $env:WORKER_HOST) { $env:WORKER_HOST = "0.0.0.0" }
if (-not $env:WORKER_PORT) { $env:WORKER_PORT = "47822" }

# Ensure Ollama server is running locally (checks default install dir and PATH)
$OllamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if (-not (Test-Path $OllamaExe)) {
    $ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($ollamaCmd) { $OllamaExe = $ollamaCmd.Source }
}
if ($OllamaExe -and (Test-Path $OllamaExe) -and -not (Get-Process -Name "ollama" -ErrorAction SilentlyContinue)) {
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

# Launch via Start-Process -RedirectStandardError to avoid PS 5.1 ErrorRecord buffering & exit-code bugs
$ErrorActionPreference = "Continue"
$proc = Start-Process -FilePath $PythonExe `
    -ArgumentList @(
        "-m", "uvicorn", "app.main:app",
        "--host", $env:WORKER_HOST,
        "--port", $env:WORKER_PORT,
        "--no-access-log",
        "--log-level", "warning"
    ) `
    -WorkingDirectory $WorkerDir `
    -NoNewWindow -Wait -PassThru `
    -RedirectStandardError $ErrLog
exit $proc.ExitCode
