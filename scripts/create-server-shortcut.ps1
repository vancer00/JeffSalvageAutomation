<#
.SYNOPSIS
    Creates a double-clickable 'Start JeffAutomation Server' shortcut on the Windows Desktop.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TargetBat = Join-Path $PSScriptRoot "Start-4080-Server.bat"
$IconPath = Join-Path $RepoRoot "assets\app-icon.ico"
$DesktopDir = [Environment]::GetFolderPath("Desktop")
if (-not $DesktopDir) {
    $DesktopDir = Join-Path $env:USERPROFILE "Desktop"
}
$ShortcutPath = Join-Path $DesktopDir "Start JeffAutomation Server.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($ShortcutPath)
$shortcut.TargetPath = $TargetBat
$shortcut.WorkingDirectory = $RepoRoot
if (Test-Path $IconPath) {
    $shortcut.IconLocation = "$IconPath,0"
}
$shortcut.Description = "Start or restart the JeffAutomation 4080 Inference Server in the background"
$shortcut.Save()

Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green
