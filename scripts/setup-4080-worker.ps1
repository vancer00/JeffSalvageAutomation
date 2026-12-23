<#
.SYNOPSIS
    One-time setup script for the LAN Ryzen 9 7950X + RTX 4080 inference PC (Issue #7).
    - Verifies Python .venv, Ollama, and qwen3-vl:4b-instruct model
    - Generates a strong random INFERENCE_AUTH_TOKEN in .env if missing
    - Registers a hidden Windows Scheduled Task to auto-start on logon
    - Adds a LAN-only (LocalSubnet) Windows Firewall rule for TCP 47822
    - Prints LAN IP, MAC address, and Wake-on-LAN adapter readiness for Jeff's OptiPlex
#>
[CmdletBinding()]
param(
    [switch]$SkipFirewall,
    [switch]$SkipScheduledTask
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot ".env"
$EnvExample = Join-Path $RepoRoot ".env.example"
$StartScript = Join-Path $PSScriptRoot "start-4080-worker.ps1"

Write-Host "=== JeffAutomation 4080 Inference Worker Setup ===" -ForegroundColor Cyan

# 1. Virtual environment & dependencies
if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/5] Creating Python .venv..."
    $global:LASTEXITCODE = 0
    python -m venv (Join-Path $RepoRoot ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtual environment." }
}
Write-Host "[1/5] Installing shared package + inference-worker dependencies..."
$global:LASTEXITCODE = 0
& $VenvPython -m pip install -q -e $RepoRoot
if ($LASTEXITCODE -ne 0) { throw "Failed to install shared package (-e .)." }
$global:LASTEXITCODE = 0
& $VenvPython -m pip install -q -r (Join-Path $RepoRoot "inference-worker\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install inference-worker requirements." }

# 2. Verify Ollama & Class R1 co-resident vision models
Write-Host "[2/5] Checking Ollama, qwen3-vl:4b-instruct (fast), and qwen3.5:9b (TR-13B)..."
$OllamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if (-not (Test-Path $OllamaExe)) {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { $OllamaExe = $cmd.Source }
}
if (-not $OllamaExe -or -not (Test-Path $OllamaExe)) {
    Write-Warning "Ollama not found. Install Ollama and run: ollama pull qwen3-vl:4b-instruct ; ollama pull qwen3.5:9b"
} else {
    Write-Host "  Found Ollama: $OllamaExe"
    try {
        $installed = & $OllamaExe list 2>$null | Out-String
        foreach ($reqModel in @("qwen3-vl:4b-instruct", "qwen3.5:9b")) {
            if ($installed -match [regex]::Escape($reqModel)) {
                Write-Host "  Model ready: $reqModel" -ForegroundColor Green
            } else {
                Write-Warning "Model missing: $reqModel  (install with: ollama pull $reqModel)"
            }
        }
    } catch {
        Write-Warning "Could not query 'ollama list'. Ensure both qwen3-vl:4b-instruct and qwen3.5:9b are pulled."
    }
}

# 3. Ensure .env with strong random bearer token (UTF-8 no BOM)
Write-Host "[3/5] Configuring .env with strong random INFERENCE_AUTH_TOKEN..."
if (-not (Test-Path $EnvFile)) {
    Copy-Item $EnvExample $EnvFile
}
$envLines = @(Get-Content $EnvFile)
$tokenLine = $envLines | Where-Object { $_ -match '^INFERENCE_AUTH_TOKEN=' } | Select-Object -First 1
$needsToken = (-not $tokenLine) -or ($tokenLine -match '^INFERENCE_AUTH_TOKEN=\s*$') -or ($tokenLine -match 'replace-with-random-shared-secret')
if ($needsToken) {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    $newToken = ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
    if ($tokenLine) {
        $envLines = @($envLines | ForEach-Object {
            if ($_ -match '^INFERENCE_AUTH_TOKEN=') { "INFERENCE_AUTH_TOKEN=$newToken" } else { $_ }
        })
    } else {
        $envLines += "INFERENCE_AUTH_TOKEN=$newToken"
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($EnvFile, [string[]]$envLines, $utf8NoBom)
    Write-Host "  Generated new 256-bit INFERENCE_AUTH_TOKEN in .env" -ForegroundColor Green
} else {
    Write-Host "  Existing INFERENCE_AUTH_TOKEN preserved in .env"
}

# 4. Register silent Windows Scheduled Task (AtStartup + AtLogOn when elevated) (#81)
if (-not $SkipScheduledTask) {
    Write-Host "[4/5] Registering silent Windows Scheduled Task 'JeffAutomation-4080-Worker'..."
    $isAdminTask = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
    try {
        $action = New-ScheduledTaskAction -Execute "powershell.exe" `
            -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File `"$StartScript`""
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -StartWhenAvailable `
            -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 999 `
            -RestartInterval (New-TimeSpan -Minutes 1)
        if ($isAdminTask) {
            $triggers = @(
                (New-ScheduledTaskTrigger -AtStartup),
                (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME)
            )
            $principal = New-ScheduledTaskPrincipal `
                -UserId $env:USERNAME `
                -LogonType S4U `
                -RunLevel Highest
            Register-ScheduledTask `
                -TaskName "JeffAutomation-4080-Worker" `
                -Action $action `
                -Trigger $triggers `
                -Settings $settings `
                -Principal $principal `
                -Description "Stateless RAM-only JeffAutomation RTX 4080 Vision Worker (LAN port 47822)" `
                -Force | Out-Null
            Write-Host "  Scheduled Task registered (AtStartup + AtLogOn, S4U headless)." -ForegroundColor Green
        } else {
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
            Register-ScheduledTask `
                -TaskName "JeffAutomation-4080-Worker" `
                -Action $action `
                -Trigger $trigger `
                -Settings $settings `
                -Description "Stateless RAM-only JeffAutomation RTX 4080 Vision Worker (LAN port 47822)" `
                -Force | Out-Null
            Write-Warning "Registered AtLogOn only (non-elevated). Re-run scripts\setup-4080-worker.ps1 as Administrator for unattended boot-time (AtStartup/S4U) supervision."
        }
    } catch {
        Write-Warning "Could not register Scheduled Task (try running as Administrator): $($_.Exception.Message)"
    }
}

# 5. LAN-only Firewall Rule (requires Elevation if not already Admin)
if (-not $SkipFirewall) {
    Write-Host "[5/5] Checking Windows Firewall rule for TCP 47822 (LocalSubnet only)..."
    $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
    if ($isAdmin) {
        $existing = Get-NetFirewallRule -DisplayName "JeffAutomation 4080 Worker (LAN Only)" -ErrorAction SilentlyContinue
        if ($existing) { Remove-NetFirewallRule -InputObject $existing }
        New-NetFirewallRule `
            -DisplayName "JeffAutomation 4080 Worker (LAN Only)" `
            -Direction Inbound `
            -Action Allow `
            -Protocol TCP `
            -LocalPort 47822 `
            -RemoteAddress LocalSubnet `
            -Profile Private | Out-Null
        Write-Host "  Firewall rule created (Private network / LocalSubnet only)." -ForegroundColor Green
    } else {
        Write-Warning "Not running as Administrator; run this once in an elevated PowerShell to add the LAN-only firewall rule:"
        Write-Host '  New-NetFirewallRule -DisplayName "JeffAutomation 4080 Worker (LAN Only)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 47822 -RemoteAddress LocalSubnet -Profile Private'
    }
}

# Print LAN IP, MAC Address & Wake-on-LAN readiness
Write-Host ""
Write-Host "=== Network & Wake-on-LAN Info (Paste into Jeff's OptiPlex Settings) ===" -ForegroundColor Yellow
$adapters = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.HardwareInterface -eq $true }
foreach ($nic in $adapters) {
    $ip = (Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -First 1).IPAddress
    $wol = Get-NetAdapterAdvancedProperty -Name $nic.Name -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName -match "Wake on Magic Packet|Wake on Pattern" }
    Write-Host ("  Adapter : {0} ({1})" -f $nic.Name, $nic.InterfaceDescription)
    Write-Host ("  LAN IP  : http://{0}:47822" -f $ip)
    Write-Host ("  MAC     : {0}" -f ($nic.MacAddress -replace '-', ':'))
    if ($wol) {
        foreach ($prop in $wol) {
            Write-Host ("  WoL     : {0} = {1}" -f $prop.DisplayName, $prop.DisplayValue)
        }
    } else {
        Write-Host "  WoL     : Check BIOS + Device Manager -> Power Management -> Allow Magic Packet"
    }
}
Write-Host ""
Write-Host "Setup complete! Start now with: Start-ScheduledTask -TaskName 'JeffAutomation-4080-Worker'" -ForegroundColor Green
