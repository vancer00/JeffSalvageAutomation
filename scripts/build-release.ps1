<#
.SYNOPSIS
    Builds standalone JeffAutomation.exe, Chrome/Edge MV3 side panel extension,
    and packages dist\JeffAutomation-OptiPlex.zip (Issue #17, #48, #53, #54).

.PARAMETER Version
    Optional MAJOR.MINOR.PATCH version (e.g. 1.0.11). When provided, syncs both
    shared/version.py and browser-extension/manifest.json before building.

.PARAMETER Notes
    Optional short release notes embedded into update-manifest.json.

.PARAMETER Publish
    Atomically publish the built zip (versioned filename) and update-manifest.json
    into the 4080 LAN server releases directory (%LOCALAPPDATA%\JeffAutomationServer\releases
    by default, or -ReleasesDir / WORKER_RELEASES_DIR from .env).

.PARAMETER ReleasesDir
    Optional explicit destination directory used with -Publish.

.PARAMETER SkipUiBuild
    Skip rebuilding ui/dist and browser-extension/sidepanel (for CI jobs that already built UI).
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Notes = "",
    [switch]$Publish,
    [string]$ReleasesDir = "",
    [switch]$SkipUiBuild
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

function Invoke-Checked {
    param([string]$Description, [scriptblock]$Command)
    $global:LASTEXITCODE = 0
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE"
    }
}

function Import-DotEnv {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return }
    Get-Content $Path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#")) { return }
        $idx = $line.IndexOf("=")
        if ($idx -lt 1) { return }
        $k = $line.Substring(0, $idx).Trim()
        $v = $line.Substring($idx + 1).Trim()
        if (($v.StartsWith('"') -and $v.EndsWith('"') -and $v.Length -ge 2) -or
            ($v.StartsWith("'") -and $v.EndsWith("'") -and $v.Length -ge 2)) {
            $v = $v.Substring(1, $v.Length - 2)
        } else {
            $hashIdx = $v.IndexOf(" #")
            if ($hashIdx -ge 0) { $v = $v.Substring(0, $hashIdx).Trim() }
        }
        if ($k -and -not [Environment]::GetEnvironmentVariable($k, "Process")) {
            [Environment]::SetEnvironmentVariable($k, $v, "Process")
        }
    }
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
Import-DotEnv -Path (Join-Path $RepoRoot ".env")

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $VenvPython = "python"
}

$VersionPyPath = Join-Path $RepoRoot "shared\version.py"
$ManifestJsonPath = Join-Path $RepoRoot "browser-extension\manifest.json"
$PyprojectPath = Join-Path $RepoRoot "pyproject.toml"
$UiPkgPath = Join-Path $RepoRoot "ui\package.json"

# 0. Resolve & optionally sync canonical version
if ($Version) {
    $CleanVersion = $Version.Trim().TrimStart("v", "V")
    if ($CleanVersion -notmatch '^\d+\.\d+\.\d+$') {
        throw "Invalid -Version '$Version'. Expected MAJOR.MINOR.PATCH (e.g. 1.0.11)."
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

    if (Test-Path $PyprojectPath) {
        $ppText = [System.IO.File]::ReadAllText($PyprojectPath)
        $updatedPp = [System.Text.RegularExpressions.Regex]::Replace(
            $ppText,
            '(?m)^(version\s*=\s*)"[^"]+"',
            "`${1}`"$CleanVersion`""
        )
        Write-TextUtf8NoBom -Path $PyprojectPath -Text $updatedPp
    }

    if (Test-Path $UiPkgPath) {
        $pkgText = [System.IO.File]::ReadAllText($UiPkgPath)
        $updatedPkg = [System.Text.RegularExpressions.Regex]::Replace(
            $pkgText,
            '("version"\s*:\s*)"[^"]+"',
            "`${1}`"$CleanVersion`""
        )
        Write-TextUtf8NoBom -Path $UiPkgPath -Text $updatedPkg
    }

    $ResolvedVersion = $CleanVersion
    Write-Host "Synced canonical version to $ResolvedVersion (version.py + manifest.json + pyproject.toml + ui/package.json)" -ForegroundColor Cyan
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
if ($SkipUiBuild) {
    Write-Host "[1/4] Skipping React UI build (-SkipUiBuild)..."
} else {
    Write-Host "[1/4] Building shared React UI (Desktop + Side Panel)..."
    Set-Location (Join-Path $RepoRoot "ui")
    if (-not (Test-Path "node_modules")) {
        Invoke-Checked "npm ci" { npm ci }
    }
    Invoke-Checked "npm run build" { npm run build }
    Invoke-Checked "npm run build:sidepanel" { npm run build:sidepanel }
}

# 2. Build standalone portable JeffAutomation.exe via PyInstaller
Write-Host "[2/4] Packaging standalone JeffAutomation.exe..."
Set-Location $RepoRoot
$LegacyOnefileExe = Join-Path $RepoRoot "dist\JeffAutomation.exe"
if (Test-Path $LegacyOnefileExe) {
    Remove-Item -Force $LegacyOnefileExe
    Write-Host "      Removed stale legacy root dist\JeffAutomation.exe (--onefile artifact)." -ForegroundColor Gray
}
Invoke-Checked "PyInstaller" { & $VenvPython -m PyInstaller --noconfirm --clean JeffAutomation.spec }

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
$PublishedZipName = "JeffAutomation-OptiPlex-v$ResolvedVersion.zip"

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

# 5. Optional atomic publish to 4080 LAN server releases directory (versioned filename avoids download locks)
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

    $PubZip = Join-Path $TargetDir $PublishedZipName
    $PubZipTmp = "$PubZip.tmp"
    Copy-Item -Path $ZipPath -Destination $PubZipTmp -Force
    Move-FileAtomic -SourcePath $PubZipTmp -DestPath $PubZip

    $PubManifestObj = [ordered]@{
        version    = $ResolvedVersion
        filename   = $PublishedZipName
        sha256     = $Hash
        size_bytes = [int64]$SizeBytes
        built_at   = $BuiltAt
        notes      = $Notes
    }
    $PubManifestJson = ($PubManifestObj | ConvertTo-Json -Depth 4)

    # Write manifest LAST so clients never observe a manifest pointing at a half-copied zip
    $PubManifest = Join-Path $TargetDir "update-manifest.json"
    $PubManifestTmp = "$PubManifest.tmp"
    Write-TextUtf8NoBom -Path $PubManifestTmp -Text $PubManifestJson
    Move-FileAtomic -SourcePath $PubManifestTmp -DestPath $PubManifest

    # Prune superseded zips best-effort (ignores any zip actively streaming to a client)
    Get-ChildItem -Path $TargetDir -Filter "JeffAutomation-OptiPlex*.zip" -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne $PublishedZipName } |
        ForEach-Object { Remove-Item -Path $_.FullName -Force -ErrorAction SilentlyContinue }

    Write-Host ""
    Write-Host "  PUBLISHED LIVE TO 4080 LAN FEED!" -ForegroundColor Green
    Write-Host "  Folder  : $TargetDir" -ForegroundColor Green
    Write-Host "  File    : $PublishedZipName" -ForegroundColor Gray
    Write-Host "  Version : v$ResolvedVersion (Jeff's OptiPlex will detect it automatically)" -ForegroundColor Cyan
}
