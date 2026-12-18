<#
.SYNOPSIS
    Builds standalone JeffAutomation.exe, Chrome/Edge MV3 side panel extension,
    and packages dist\JeffAutomation-OptiPlex.zip (Issue #17, #48).

.PARAMETER Version
    Optional MAJOR.MINOR.PATCH version (e.g. 1.0.8). When provided, syncs both
    shared/version.py and browser-extension/manifest.json before building.

.PARAMETER Notes
    Optional short release notes embedded into update-manifest.json.

.PARAMETER Publish
    Atomically publish the built zip and update-manifest.json into the 4080
    LAN server releases directory (%LOCALAPPDATA%\JeffAutomationServer\releases
    by default, or -ReleasesDir / WORKER_RELEASES_DIR).

.PARAMETER ReleasesDir
    Optional explicit destination directory used with -Publish.
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Notes = "",
    [switch]$Publish,
    [string]$ReleasesDir = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Add-Type -AssemblyName System.IO.Compression.FileSystem

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-TextUtf8NoBom {
    param([string]$Path, [string]$Text)
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom)
}

function Move-FileAtomic {
    param([string]$SourcePath, [string]$DestPath)
    if (Test-Path $DestPath) {
        [System.IO.File]::Replace($SourcePath, $DestPath, [NullString]::Value)
    } else {
        [System.IO.File]::Move($SourcePath, $DestPath)
    }
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $VenvPython = "python"
}

$VersionPyPath = Join-Path $RepoRoot "shared\version.py"
$ManifestJsonPath = Join-Path $RepoRoot "browser-extension\manifest.json"

# 0. Resolve & optionally sync canonical version
if ($Version) {
    $CleanVersion = $Version.Trim().TrimStart("v", "V")
    if ($CleanVersion -notmatch '^\d+\.\d+\.\d+$') {
        throw "Invalid -Version '$Version'. Expected MAJOR.MINOR.PATCH (e.g. 1.0.8)."
    }
    $pyText = [System.IO.File]::ReadAllText($VersionPyPath)
    $updatedPy = [System.Text.RegularExpressions.Regex]::Replace(
        $pyText,
        'APP_VERSION\s*=\s*"[^"]+"',
        "APP_VERSION = `"$CleanVersion`""
    )
    Write-TextUtf8NoBom -Path $VersionPyPath -Text $updatedPy

    $extText = [System.IO.File]::ReadAllText($ManifestJsonPath)
    $updatedExt = [System.Text.RegularExpressions.Regex]::Replace(
        $extText,
        '("version"\s*:\s*)"[^"]+"',
        "`${1}`"$CleanVersion`""
    )
    Write-TextUtf8NoBom -Path $ManifestJsonPath -Text $updatedExt
    $ResolvedVersion = $CleanVersion
    Write-Host "Synced canonical version to $ResolvedVersion (shared/version.py + manifest.json)" -ForegroundColor Cyan
} else {
    $pyText = [System.IO.File]::ReadAllText($VersionPyPath)
    $m = [System.Text.RegularExpressions.Regex]::Match($pyText, 'APP_VERSION\s*=\s*"([^"]+)"')
    if (-not $m.Success) {
        throw "Could not read APP_VERSION from $VersionPyPath"
    }
    $ResolvedVersion = $m.Groups[1].Value
}

Write-Host "=== Building JeffAutomation Portable Release v$ResolvedVersion ===" -ForegroundColor Cyan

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

# 4. Compress final zip atomically (headless-safe via .NET ZipFile) & write update-manifest.json
$ZipName = "JeffAutomation-OptiPlex.zip"
$ZipPath = Join-Path $RepoRoot "dist\$ZipName"
$ZipTmp = "$ZipPath.tmp"
if (Test-Path $ZipTmp) { Remove-Item -Force $ZipTmp }
[System.IO.Compression.ZipFile]::CreateFromDirectory($StageDir, $ZipTmp)
Move-FileAtomic -SourcePath $ZipTmp -DestPath $ZipPath

$Hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$SizeBytes = (Get-Item -Path $ZipPath).Length
$BuiltAt = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:sszzz")

$ManifestObj = [ordered]@{
    version    = $ResolvedVersion
    filename   = $ZipName
    sha256     = $Hash
    size_bytes = [int64]$SizeBytes
    built_at   = $BuiltAt
    notes      = $Notes
}
$ManifestJson = ($ManifestObj | ConvertTo-Json -Depth 4)
$DistManifestPath = Join-Path $RepoRoot "dist\update-manifest.json"
$DistManifestTmp = "$DistManifestPath.tmp"
Write-TextUtf8NoBom -Path $DistManifestTmp -Text $ManifestJson
Move-FileAtomic -SourcePath $DistManifestTmp -DestPath $DistManifestPath

Write-Host "[4/4] Release bundle ready: $ZipPath" -ForegroundColor Green
Write-Host "      Version : v$ResolvedVersion" -ForegroundColor Gray
Write-Host "      SHA-256 : $Hash" -ForegroundColor Gray

# 5. Optional atomic publish to 4080 LAN server releases directory
if ($Publish) {
    $TargetDir = $ReleasesDir
    if (-not $TargetDir) { $TargetDir = $env:WORKER_RELEASES_DIR }
    if (-not $TargetDir) {
        if ($env:LOCALAPPDATA) {
            $TargetDir = Join-Path $env:LOCALAPPDATA "JeffAutomationServer\releases"
        } else {
            $TargetDir = Join-Path $HOME ".jeff_automation_server\releases"
        }
    }
    New-Item -ItemType Directory -Force $TargetDir | Out-Null

    $PubZip = Join-Path $TargetDir $ZipName
    $PubZipTmp = "$PubZip.tmp"
    Copy-Item -Path $ZipPath -Destination $PubZipTmp -Force
    Move-FileAtomic -SourcePath $PubZipTmp -DestPath $PubZip

    # Write manifest LAST so clients never observe a manifest pointing at a half-copied zip
    $PubManifest = Join-Path $TargetDir "update-manifest.json"
    $PubManifestTmp = "$PubManifest.tmp"
    Write-TextUtf8NoBom -Path $PubManifestTmp -Text $ManifestJson
    Move-FileAtomic -SourcePath $PubManifestTmp -DestPath $PubManifest

    Write-Host ""
    Write-Host "  PUBLISHED LIVE TO 4080 LAN FEED!" -ForegroundColor Green
    Write-Host "  Folder  : $TargetDir" -ForegroundColor Green
    Write-Host "  Version : v$ResolvedVersion (Jeff's OptiPlex will detect it automatically)" -ForegroundColor Cyan
}
