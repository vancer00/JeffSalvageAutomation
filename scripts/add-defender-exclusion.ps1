<#
.SYNOPSIS
    Optional one-time Windows Defender folder exclusion and install-path check for JeffAutomation (#76).

.DESCRIPTION
    Because JeffAutomation.exe and its bundled _internal\ DLLs are unsigned and replaced on every
    1-click LAN update, Windows Defender real-time/cloud scanning can pause launch for 10-30+ seconds.
    Run this script once as Administrator on the client PC (Dell OptiPlex) to verify the install
    location and optionally add a Windows Defender exclusion for C:\JeffAutomation.

.PARAMETER InstallDir
    Installed JeffAutomation folder (default: C:\JeffAutomation).

.EXAMPLE
    .\scripts\add-defender-exclusion.ps1 -WhatIf

.EXAMPLE
    .\scripts\add-defender-exclusion.ps1 -InstallDir "C:\JeffAutomation"
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = "Medium")]
param(
    [string]$InstallDir = "C:\JeffAutomation"
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    throw "InstallDir cannot be empty."
}

$Resolved = [System.IO.Path]::GetFullPath($InstallDir.Trim()).TrimEnd('\', '/')
if ($Resolved.Length -le 3 -or $Resolved -match '^[A-Za-z]:$') {
    throw "Refusing to add a Windows Defender exclusion for a drive root: '$Resolved'."
}

Write-Host "Checking JeffAutomation install directory: $Resolved" -ForegroundColor Cyan

# Warn if placed inside synced or high-churn user folders
$RiskyPatterns = @("\Downloads", "\Desktop", "\Documents", "\OneDrive")
$IsRisky = $false
foreach ($pat in $RiskyPatterns) {
    if ($Resolved.IndexOf($pat, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
        $IsRisky = $true
        Write-Warning "Install path contains '$pat'. For fastest startup and clean LAN updates, move it to an isolated folder like C:\JeffAutomation."
    }
}

$ExePath = Join-Path $Resolved "JeffAutomation.exe"
$InternalDir = Join-Path $Resolved "_internal"
if ((Test-Path $ExePath) -and -not (Test-Path $InternalDir)) {
    Write-Warning "Found JeffAutomation.exe without an _internal\ folder. This looks like a legacy pre-v1.0.5 --onefile binary (much slower startup). Replace it with the latest --onedir release zip."
} elseif (Test-Path $ExePath) {
    $SizeMb = [math]::Round((Get-Item $ExePath).Length / 1MB, 2)
    Write-Host "  Found JeffAutomation.exe ($SizeMb MB) alongside _internal\ (current --onedir layout)." -ForegroundColor Green
} else {
    Write-Warning "JeffAutomation.exe not found yet at '$ExePath' (exclusion can still be added beforehand)."
}

# Check Desktop & Taskbar shortcuts for stale targets pointing outside $Resolved
try {
    $ShortcutRoots = @(
        [Environment]::GetFolderPath("Desktop"),
        (Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar")
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -ErrorAction SilentlyContinue) }

    $WshShell = New-Object -ComObject WScript.Shell
    foreach ($root in $ShortcutRoots) {
        Get-ChildItem -Path $root -Filter "*.lnk" -ErrorAction SilentlyContinue | ForEach-Object {
            $lnk = $WshShell.CreateShortcut($_.FullName)
            $target = $lnk.TargetPath
            if ($target -and $target -match 'JeffAutomation\.exe$' -and ($target -notlike "$Resolved\*")) {
                Write-Warning "Shortcut '$($_.Name)' points to '$target' instead of '$ExePath'."
            }
        }
    }
} catch {
    # Best-effort shortcut audit
}

if ($IsRisky) {
    Write-Warning "Aborting automatic exclusion because '$Resolved' is inside a broad/synced folder. Move JeffAutomation to C:\JeffAutomation first."
    exit 1
}

if (-not (Get-Command Add-MpPreference -ErrorAction SilentlyContinue)) {
    Write-Warning "Windows Defender cmdlet Add-MpPreference is not available on this system."
    exit 0
}

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $IsAdmin -and -not $WhatIfPreference) {
    Write-Error "Please run this script in an elevated (Run as Administrator) PowerShell window to add a Windows Defender exclusion."
    exit 1
}

if ($PSCmdlet.ShouldProcess($Resolved, "Add Windows Defender folder exclusion (Add-MpPreference)")) {
    Add-MpPreference -ExclusionPath $Resolved
    Write-Host "Added Windows Defender exclusion for: $Resolved" -ForegroundColor Green
    Write-Host "Future app launches and 1-click LAN updates will skip real-time/cloud re-scanning of this folder." -ForegroundColor Gray
}
