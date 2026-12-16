<#
.SYNOPSIS
    Builds standalone JeffAutomation.exe, Chrome/Edge MV3 side panel extension,
    and packages dist\JeffAutomation-OptiPlex.zip (Issue #17).
#>
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Add-Type -AssemblyName System.IO.Compression.FileSystem

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $VenvPython = "python"
}

Write-Host "=== Building JeffAutomation Portable Release ===" -ForegroundColor Cyan

# 1. Build shared React UI (Desktop bundle + Chrome/Edge Side Panel bundle)
Write-Host "[1/4] Building shared React UI (Desktop + Side Panel)..."
Set-Location (Join-Path $RepoRoot "ui")
if (-not (Test-Path "node_modules")) {
    npm ci
}
npm run build
npm run build:sidepanel

# 2. Build standalone portable JeffAutomation.exe via PyInstaller
Write-Host "[2/4] Packaging standalone JeffAutomation.exe..."
Set-Location $RepoRoot
& $VenvPython -m PyInstaller --noconfirm --clean JeffAutomation.spec

# 3. Assemble JeffAutomation-OptiPlex staging bundle (--onedir for instant startup)
Write-Host "[3/4] Assembling portable OptiPlex zip..."
$StageDir = Join-Path $RepoRoot "dist\JeffAutomation-OptiPlex"
if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
New-Item -ItemType Directory -Force $StageDir | Out-Null

$OnedirOut = Join-Path $RepoRoot "dist\JeffAutomation"
Copy-Item -Recurse (Join-Path $OnedirOut "*") $StageDir
Copy-Item (Join-Path $RepoRoot "QUICKSTART-JEFF.md") (Join-Path $StageDir "QUICKSTART-JEFF.md")

$ExtOut = Join-Path $StageDir "browser-extension"
New-Item -ItemType Directory -Force $ExtOut | Out-Null
Copy-Item (Join-Path $RepoRoot "browser-extension\manifest.json") (Join-Path $ExtOut "manifest.json")
Copy-Item -Recurse (Join-Path $RepoRoot "browser-extension\icons") (Join-Path $ExtOut "icons")
Copy-Item -Recurse (Join-Path $RepoRoot "browser-extension\src") (Join-Path $ExtOut "src")
Copy-Item -Recurse (Join-Path $RepoRoot "browser-extension\sidepanel") (Join-Path $ExtOut "sidepanel")

# 4. Compress final zip (headless-safe via .NET ZipFile)
$ZipPath = Join-Path $RepoRoot "dist\JeffAutomation-OptiPlex.zip"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
[System.IO.Compression.ZipFile]::CreateFromDirectory($StageDir, $ZipPath)

Write-Host "[4/4] Release bundle ready: $ZipPath" -ForegroundColor Green
