"""100% LAN self-updater for JeffAutomation OptiPlex installs (Issue #48).

Downloads published release bundles exclusively from the configured same-LAN
4080 inference worker (zero external internet calls), verifies SHA-256, extracts
with zip-slip protection, strips Windows Mark-of-the-Web, and hands off an
in-place swap with automatic rollback to a detached PowerShell helper script.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx

from shared.version import APP_VERSION, is_newer_version, normalize_version

from .store import EphemeralSessionStore

UpdateState = Literal[
    "idle",
    "checking",
    "available",
    "downloading",
    "verifying",
    "applying",
    "up_to_date",
    "error",
]

MANAGED_INSTALL_ITEMS: tuple[str, ...] = (
    "JeffAutomation.exe",
    "_internal",
    "browser-extension",
    "QUICKSTART-JEFF.md",
)

StatusCallback = Callable[[dict[str, Any]], Awaitable[None]]

APPLY_UPDATE_SCRIPT = r"""[CmdletBinding()]
param(
    [int]$WaitPid = 0,
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$StagingDir,
    [Parameter(Mandatory = $true)][string]$UpdatesDir,
    [string]$FromVersion = "",
    [string]$ToVersion = "",
    [switch]$SkipRelaunch
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$LogPath = Join-Path $UpdatesDir "last-update.log"

function Write-Log {
    param([string]$Message)
    $ts = [DateTimeOffset]::Now.ToString("yyyy-MM-ddTHH:mm:ss.fffzzz")
    $line = "[$ts] $Message`r`n"
    try {
        New-Item -ItemType Directory -Force $UpdatesDir | Out-Null
        [System.IO.File]::AppendAllText($LogPath, $line, $Utf8NoBom)
    } catch {
        # Best effort logging
    }
}

function Invoke-WithRetry {
    param(
        [scriptblock]$Action,
        [int]$Attempts = 6,
        [int]$DelayMs = 400
    )
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            return & $Action
        } catch {
            if ($i -eq $Attempts) { throw }
            Start-Sleep -Milliseconds $DelayMs
        }
    }
}

function Write-Utf8File {
    param([string]$Path, [string]$Text)
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom)
}

if (Test-Path $LogPath) {
    Remove-Item -Force $LogPath -ErrorAction SilentlyContinue
}
Write-Log "Starting swap: from=$FromVersion to=$ToVersion waitPid=$WaitPid"
Write-Log "Paths: install=$InstallDir staging=$StagingDir"

if ($WaitPid -gt 0) {
    $deadline = (Get-Date).AddSeconds(25)
    while ((Get-Date) -lt $deadline) {
        $proc = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
        if (-not $proc) { break }
        Start-Sleep -Milliseconds 250
    }
    $stillRunning = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
    if ($stillRunning) {
        $msg = "Update aborted because old process $WaitPid did not exit within 25 seconds."
        Write-Log "ERROR: $msg"
        $FailMarker = Join-Path $UpdatesDir "update-failed.txt"
        Write-Utf8File -Path $FailMarker -Text $msg
        exit 1
    }
    Write-Log "Old process $WaitPid exited cleanly."
    Start-Sleep -Milliseconds 300
}

$BackupDir = Join-Path $InstallDir "_update_backup"
$MovedItems = New-Object System.Collections.Generic.List[string]
$ExtBackedUp = $false
$SwapSucceeded = $false
$RollbackClean = $false

try {
    if (Test-Path $BackupDir) {
        Invoke-WithRetry { Remove-Item -Recurse -Force $BackupDir }
    }
    New-Item -ItemType Directory -Force $BackupDir | Out-Null

    $CoreItems = @("JeffAutomation.exe", "_internal", "QUICKSTART-JEFF.md")
    foreach ($item in $CoreItems) {
        $srcOld = Join-Path $InstallDir $item
        $dstBak = Join-Path $BackupDir $item
        if (Test-Path $srcOld) {
            Write-Log "Backing up $item"
            Invoke-WithRetry { Move-Item -Path $srcOld -Destination $dstBak -Force }
            $MovedItems.Add($item)
        }
    }

    $ExtDir = Join-Path $InstallDir "browser-extension"
    $ExtBak = Join-Path $BackupDir "browser-extension"
    $ExtStaged = Join-Path $StagingDir "browser-extension"
    if ((Test-Path $ExtDir) -and (Test-Path $ExtStaged)) {
        Write-Log "Backing up browser-extension"
        Invoke-WithRetry {
            if (Test-Path $ExtBak) {
                Remove-Item -Path $ExtBak -Recurse -Force
            }
            Copy-Item -Path $ExtDir -Destination $ExtBak -Recurse -Force
        }
        $ExtBackedUp = $true
    }

    foreach ($item in $CoreItems) {
        $srcNew = Join-Path $StagingDir $item
        $dstNew = Join-Path $InstallDir $item
        if (Test-Path $srcNew) {
            Write-Log "Installing $item"
            Invoke-WithRetry {
                if (Test-Path $dstNew) {
                    Remove-Item -Path $dstNew -Recurse -Force
                }
                Copy-Item -Path $srcNew -Destination $dstNew -Recurse -Force
            }
        }
    }

    if (Test-Path $ExtStaged) {
        Write-Log "Updating browser-extension in place"
        New-Item -ItemType Directory -Force $ExtDir | Out-Null

        # Prune obsolete hashed Vite sidepanel assets so stale bundles do not accumulate
        $OldAssets = Join-Path $ExtDir "sidepanel\assets"
        $NewAssets = Join-Path $ExtStaged "sidepanel\assets"
        if ((Test-Path $OldAssets) -and (Test-Path $NewAssets)) {
            $newNames = @{}
            Get-ChildItem -Path $NewAssets -File | ForEach-Object { $newNames[$_.Name] = $true }
            Get-ChildItem -Path $OldAssets -File | ForEach-Object {
                if (-not $newNames.ContainsKey($_.Name)) {
                    Remove-Item -Path $_.FullName -Force -ErrorAction SilentlyContinue
                }
            }
        }

        Invoke-WithRetry {
            Copy-Item -Path (Join-Path $ExtStaged "*") -Destination $ExtDir -Recurse -Force
        }
    }

    # Verify new executable exists before declaring success
    $NewExe = Join-Path $InstallDir "JeffAutomation.exe"
    if (-not (Test-Path $NewExe)) {
        throw "Staged update is missing JeffAutomation.exe after swap."
    }

    $SwapSucceeded = $true
    Write-Log "Swap succeeded for version $ToVersion"
} catch {
    $errMsg = $_.Exception.Message
    Write-Log "ERROR during swap: $errMsg -- initiating rollback"
    $RollbackClean = $true

    foreach ($item in $MovedItems) {
        $dst = Join-Path $InstallDir $item
        $bak = Join-Path $BackupDir $item
        if (Test-Path $dst) {
            Remove-Item -Path $dst -Recurse -Force -ErrorAction SilentlyContinue
        }
        if (Test-Path $bak) {
            try {
                Invoke-WithRetry { Move-Item -Path $bak -Destination $dst -Force }
                Write-Log "Restored $item"
            } catch {
                $RollbackClean = $false
                Write-Log "Rollback warning for ${item}: $($_.Exception.Message)"
            }
        }
    }

    if ($ExtBackedUp) {
        $ExtDir = Join-Path $InstallDir "browser-extension"
        $ExtBak = Join-Path $BackupDir "browser-extension"
        try {
            New-Item -ItemType Directory -Force $ExtDir | Out-Null
            # Prune newly added assets from failed update before restoring backup
            $CurAssets = Join-Path $ExtDir "sidepanel\assets"
            $BakAssets = Join-Path $ExtBak "sidepanel\assets"
            if ((Test-Path $CurAssets) -and (Test-Path $BakAssets)) {
                $bakNames = @{}
                Get-ChildItem -Path $BakAssets -File | ForEach-Object { $bakNames[$_.Name] = $true }
                Get-ChildItem -Path $CurAssets -File | ForEach-Object {
                    if (-not $bakNames.ContainsKey($_.Name)) {
                        Remove-Item -Path $_.FullName -Force -ErrorAction SilentlyContinue
                    }
                }
            }
            Invoke-WithRetry {
                Copy-Item -Path (Join-Path $ExtBak "*") -Destination $ExtDir -Recurse -Force
            }
            Write-Log "Restored browser-extension"
        } catch {
            $RollbackClean = $false
            Write-Log "Rollback warning for browser-extension: $($_.Exception.Message)"
        }
    }

    $FailMarker = Join-Path $UpdatesDir "update-failed.txt"
    $failText = "Update to v$ToVersion failed and was rolled back: $errMsg"
    Write-Utf8File -Path $FailMarker -Text $failText
} finally {
    if ($SwapSucceeded -or $RollbackClean) {
        Remove-Item -Path $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    $StagingRoot = Join-Path $UpdatesDir "staging"
    if (Test-Path $StagingRoot) {
        Remove-Item -Path $StagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    } elseif (Test-Path $StagingDir) {
        Remove-Item -Path $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    $PartFile = Join-Path $UpdatesDir "download.zip.part"
    Remove-Item -Path $PartFile -Force -ErrorAction SilentlyContinue
}

if ($SwapSucceeded) {
    $OkMarker = Join-Path $UpdatesDir "just-updated.json"
    $payload = (@{ from = $FromVersion; to = $ToVersion } | ConvertTo-Json -Compress)
    Write-Utf8File -Path $OkMarker -Text $payload
}

if (-not $SkipRelaunch) {
    $ExeToRun = Join-Path $InstallDir "JeffAutomation.exe"
    if (Test-Path $ExeToRun) {
        Write-Log "Relaunching $ExeToRun"
        Start-Process -FilePath $ExeToRun -WorkingDirectory $InstallDir
    }
}

if ($SwapSucceeded) { exit 0 } else { exit 1 }
"""


class UpdateTransportProtocol(Protocol):
    """Protocol for fetching update metadata and zip stream from the 4080 LAN server."""

    async def fetch_latest_manifest(self) -> dict[str, Any]: ...

    async def download_package(
        self,
        dest_path: Path,
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> str:
        """Stream zip to dest_path and return its lowercase SHA-256 hex digest."""
        ...


class HttpUpdateTransport:
    """HTTP transport pulling release zips strictly from the configured LAN 4080 worker."""

    def __init__(self, store: EphemeralSessionStore) -> None:
        self._store = store

    def _base_and_headers(self) -> tuple[str, dict[str, str]]:
        cfg = self._store.load_hub_config()
        url = cfg.worker_url.rstrip("/")
        headers: dict[str, str] = {}
        if cfg.worker_auth_token:
            headers["Authorization"] = f"Bearer {cfg.worker_auth_token}"
        return url, headers

    async def fetch_latest_manifest(self) -> dict[str, Any]:
        url, headers = self._base_and_headers()
        if not url:
            return {"available": False}
        async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
            resp = await client.get(f"{url}/v1/updates/latest", headers=headers)
            if resp.status_code == 404:
                return {"available": False}
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"available": False}

    async def download_package(
        self,
        dest_path: Path,
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> str:
        url, headers = self._base_and_headers()
        if not url:
            raise RuntimeError("4080 server URL is not configured")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        downloaded = 0
        async with (
            httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=5.0), trust_env=False) as client,
            client.stream("GET", f"{url}/v1/updates/download", headers=headers) as resp,
        ):
            resp.raise_for_status()
            total_hdr = resp.headers.get("content-length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            last_report = 0.0
            with dest_path.open("wb") as fh:
                async for chunk in resp.aiter_bytes(chunk_size=262144):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    should_report = now - last_report >= 0.12 or (total and downloaded >= total)
                    if on_progress and should_report:
                        last_report = now
                        await on_progress(downloaded, total)
        if on_progress:
            await on_progress(downloaded, total or downloaded)
        return hasher.hexdigest().lower()


def extract_zip_safely(zip_path: Path, dest_dir: Path) -> None:
    """Extract a zip archive while rejecting path traversal (zip-slip) entries."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member = info.filename
            if member.startswith(("/", "\\")) or ":" in member.split("/", 1)[0]:
                raise ValueError(f"Unsafe absolute archive entry rejected: {member!r}")
            target = (dest_dir / member).resolve()
            if target != dest_root and not str(target).startswith(str(dest_root) + os.sep):
                raise ValueError(f"Zip-slip archive entry rejected: {member!r}")
        zf.extractall(dest_dir)


def strip_zone_identifiers(root_dir: Path) -> int:
    """Strip Windows Mark-of-the-Web (Zone.Identifier) streams from staged files."""
    if sys.platform != "win32" or not root_dir.exists():
        return 0
    removed = 0
    for dirpath, _dirnames, filenames in os.walk(root_dir):
        for fname in filenames:
            if not fname.lower().endswith((".dll", ".pyd", ".exe", ".ps1")):
                continue
            ads = f"{Path(dirpath) / fname}:Zone.Identifier"
            try:
                os.remove(ads)
                removed += 1
            except OSError:
                pass
    return removed


def verify_install_dir_writable(install_dir: Path) -> None:
    """Raise PermissionError if install_dir cannot be created or written to."""
    install_dir.mkdir(parents=True, exist_ok=True)
    probe = install_dir / ".jeff_update_write_test"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        probe.unlink(missing_ok=True)


def validate_staged_bundle(staging_dir: Path) -> None:
    """Ensure the extracted OptiPlex bundle contains required core files."""
    if not (staging_dir / "JeffAutomation.exe").is_file():
        raise ValueError("Update bundle is missing JeffAutomation.exe")
    if not (staging_dir / "browser-extension" / "manifest.json").is_file():
        raise ValueError("Update bundle is missing browser-extension/manifest.json")


def write_swapper_script(updates_dir: Path) -> Path:
    """Write the detached PowerShell swapper script (UTF-8 without BOM)."""
    updates_dir.mkdir(parents=True, exist_ok=True)
    script_path = updates_dir / "apply-update.ps1"
    script_path.write_text(APPLY_UPDATE_SCRIPT, encoding="utf-8", newline="\r\n")
    return script_path


def default_spawn_swapper(
    script_path: Path,
    wait_pid: int,
    install_dir: Path,
    staging_dir: Path,
    updates_dir: Path,
    from_version: str,
    to_version: str,
) -> None:
    """Launch apply-update.ps1 detached & hidden so it outlives JeffAutomation.exe."""
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-WindowStyle",
        "Hidden",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-WaitPid",
        str(wait_pid),
        "-InstallDir",
        str(install_dir),
        "-StagingDir",
        str(staging_dir),
        "-UpdatesDir",
        str(updates_dir),
        "-FromVersion",
        from_version,
        "-ToVersion",
        to_version,
    ]
    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    subprocess.Popen(
        cmd,
        cwd=str(updates_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )


@dataclass
class UpdateStatus:
    state: UpdateState = "idle"
    current_version: str = APP_VERSION
    latest_version: str = ""
    notes: str = ""
    size_bytes: int = 0
    sha256: str = ""
    built_at: str = ""
    progress: float = 0.0
    message: str = ""
    error: str = ""
    supported: bool = False
    last_checked_at: str = ""
    just_updated_from: str = ""
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "notes": self.notes,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "built_at": self.built_at,
            "progress": round(self.progress, 4),
            "message": self.message,
            "error": self.error,
            "supported": self.supported,
            "last_checked_at": self.last_checked_at,
            "just_updated_from": self.just_updated_from,
            "last_error": self.last_error,
        }


class UpdateManager:
    """Coordinates update checks, verified staging, and detached in-place swaps."""

    def __init__(
        self,
        store: EphemeralSessionStore,
        on_status_changed: StatusCallback | None = None,
        has_active_extractions: Callable[[], bool] | None = None,
        get_exit_callback: Callable[[], Callable[[], None] | None] | None = None,
        transport: UpdateTransportProtocol | None = None,
        current_version: str = APP_VERSION,
        is_frozen: bool | None = None,
        install_dir: Path | None = None,
        spawn_swapper: Callable[..., None] = default_spawn_swapper,
    ) -> None:
        self._store = store
        self._on_status_changed = on_status_changed
        self._has_active_extractions = has_active_extractions or (lambda: False)
        self._get_exit_callback = get_exit_callback or (lambda: None)
        self._transport = transport or HttpUpdateTransport(store)
        self._is_frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else is_frozen
        self._install_dir = (
            install_dir
            if install_dir is not None
            else (Path(sys.executable).resolve().parent if self._is_frozen else Path.cwd())
        )
        self._spawn_swapper = spawn_swapper
        self.updates_dir = self._store.data_dir / "updates"
        self.status = UpdateStatus(
            current_version=normalize_version(current_version),
            supported=self._is_frozen,
        )
        self._apply_lock = asyncio.Lock()
        self._last_check_monotonic: float | None = None
        self._on_menu_refresh: Callable[[], None] | None = None
        self._load_startup_markers()

    def set_menu_refresh_callback(self, callback: Callable[[], None] | None) -> None:
        self._on_menu_refresh = callback

    def _load_startup_markers(self) -> None:
        """Read and remove one-shot post-update or rollback failure markers."""
        ok_marker = self.updates_dir / "just-updated.json"
        if ok_marker.is_file():
            try:
                data = json.loads(ok_marker.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    self.status.just_updated_from = str(data.get("from", "") or "")
            except (OSError, json.JSONDecodeError):
                pass
            finally:
                ok_marker.unlink(missing_ok=True)

        fail_marker = self.updates_dir / "update-failed.txt"
        if fail_marker.is_file():
            try:
                self.status.last_error = fail_marker.read_text(encoding="utf-8-sig").strip()
            except OSError:
                pass
            finally:
                fail_marker.unlink(missing_ok=True)

    async def _emit(self) -> dict[str, Any]:
        snap = self.status.to_dict()
        if self._on_menu_refresh is not None:
            try:
                self._on_menu_refresh()
            except Exception:
                pass
        if self._on_status_changed is not None:
            await self._on_status_changed(snap)
        return snap

    async def ack_notices(self) -> dict[str, Any]:
        self.status.just_updated_from = ""
        self.status.last_error = ""
        if self.status.state == "error":
            self.status.state = "available" if is_newer_version(
                self.status.latest_version, self.status.current_version
            ) else "idle"
            self.status.error = ""
        return await self._emit()

    async def check_for_updates(
        self,
        *,
        force: bool = False,
        min_interval_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """Query the 4080 LAN server for a newer published OptiPlex bundle."""
        busy_states = {"downloading", "verifying", "applying"}
        if self._apply_lock.locked() or self.status.state in busy_states:
            return self.status.to_dict()
        now = time.monotonic()
        if (
            not force
            and min_interval_seconds > 0
            and self._last_check_monotonic is not None
            and (now - self._last_check_monotonic) < min_interval_seconds
        ):
            return self.status.to_dict()

        async with self._apply_lock:
            if self.status.state in busy_states:
                return self.status.to_dict()
            self._last_check_monotonic = now
            prev_state = self.status.state
            self.status.state = "checking"
            self.status.error = ""
            if force:
                await self._emit()

            try:
                manifest = await self._transport.fetch_latest_manifest()
            except Exception as exc:
                self.status.last_checked_at = datetime.now(UTC).isoformat()
                if force:
                    self.status.state = "error"
                    self.status.error = f"Could not check 4080 server for updates: {exc}"
                    return await self._emit()
                # Background checks stay silent when the 4080 server is offline/unreachable
                keep = prev_state in {"available", "up_to_date"}
                self.status.state = prev_state if keep else "idle"
                return self.status.to_dict()

            self.status.last_checked_at = datetime.now(UTC).isoformat()
            self._apply_manifest_to_status(manifest, force=force)
            return await self._emit()

    def _apply_manifest_to_status(self, manifest: dict[str, Any], *, force: bool) -> None:
        if not manifest.get("available"):
            self.status.state = "up_to_date" if force else "idle"
            self.status.latest_version = ""
            self.status.notes = ""
            self.status.size_bytes = 0
            self.status.sha256 = ""
            self.status.built_at = ""
            self.status.message = "You are up to date." if force else ""
            return

        remote_version = normalize_version(str(manifest.get("version", "")))
        if is_newer_version(remote_version, self.status.current_version):
            self.status.state = "available"
            self.status.latest_version = remote_version
            self.status.notes = str(manifest.get("notes", "") or "")
            self.status.size_bytes = int(manifest.get("size_bytes", 0) or 0)
            self.status.sha256 = str(manifest.get("sha256", "") or "").lower()
            self.status.built_at = str(manifest.get("built_at", "") or "")
            self.status.progress = 0.0
            self.status.message = f"Update v{remote_version} is available from your 4080 server."
        else:
            self.status.state = "up_to_date" if force else "idle"
            self.status.latest_version = remote_version
            self.status.notes = ""
            self.status.size_bytes = 0
            self.status.sha256 = ""
            self.status.built_at = ""
            self.status.message = f"Up to date (v{self.status.current_version})." if force else ""

    async def apply_update(self) -> dict[str, Any]:
        """Download, verify SHA-256, stage, and launch the detached in-place swapper."""
        busy_states = {"checking", "downloading", "verifying", "applying"}
        if self._apply_lock.locked() or self.status.state in busy_states:
            raise RuntimeError("An update check or install is already in progress")
        if self._has_active_extractions():
            raise RuntimeError("Wait for active document extractions to finish before updating")
        if not self._is_frozen:
            raise ValueError("Self-update is only supported in the packaged JeffAutomation.exe app")

        try:
            verify_install_dir_writable(self._install_dir)
        except OSError as exc:
            raise PermissionError(
                f"Install folder is not writable ({self._install_dir}): {exc}"
            ) from exc

        async with self._apply_lock:
            # Re-fetch manifest right before downloading to avoid stale cached SHA-256 TOCTOU
            fresh_manifest = await self._transport.fetch_latest_manifest()
            self.status.last_checked_at = datetime.now(UTC).isoformat()
            self._apply_manifest_to_status(fresh_manifest, force=True)

            if not is_newer_version(self.status.latest_version, self.status.current_version):
                await self._emit()
                raise ValueError("No newer update is currently available")

            expected_sha = self.status.sha256.strip().lower()
            target_version = self.status.latest_version
            if not expected_sha or len(expected_sha) != 64:
                raise ValueError("Update manifest is missing a valid SHA-256 checksum")

            self.updates_dir.mkdir(parents=True, exist_ok=True)
            part_path = self.updates_dir / "download.zip.part"
            staging_dir = self.updates_dir / "staging" / target_version
            part_path.unlink(missing_ok=True)
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)

            self.status.state = "downloading"
            self.status.progress = 0.0
            self.status.error = ""
            self.status.message = f"Downloading v{target_version} from 4080 server..."
            await self._emit()

            async def _on_dl_progress(downloaded: int, total: int) -> None:
                denom = total or self.status.size_bytes
                self.status.progress = min(0.8, 0.8 * (downloaded / denom)) if denom > 0 else 0.1
                await self._emit()

            try:
                actual_sha = await self._transport.download_package(part_path, _on_dl_progress)

                self.status.state = "verifying"
                self.status.progress = 0.85
                self.status.message = "Verifying SHA-256 checksum and extracting..."
                await self._emit()

                if not hmac.compare_digest(actual_sha.lower(), expected_sha):
                    raise ValueError("Downloaded update failed SHA-256 verification")

                await asyncio.to_thread(extract_zip_safely, part_path, staging_dir)
                await asyncio.to_thread(validate_staged_bundle, staging_dir)
                await asyncio.to_thread(strip_zone_identifiers, staging_dir)
                script_path = await asyncio.to_thread(write_swapper_script, self.updates_dir)

                self.status.state = "applying"
                self.status.progress = 0.96
                self.status.message = f"Installing v{target_version} and restarting..."
                await self._emit()

                self._spawn_swapper(
                    script_path=script_path,
                    wait_pid=os.getpid(),
                    install_dir=self._install_dir,
                    staging_dir=staging_dir,
                    updates_dir=self.updates_dir,
                    from_version=self.status.current_version,
                    to_version=target_version,
                )

                # Trigger clean exit WITHOUT purging session/ shortly after HTTP response flushes
                exit_cb = self._get_exit_callback()
                if callable(exit_cb):
                    loop = asyncio.get_running_loop()
                    loop.call_later(0.35, exit_cb)

                return self.status.to_dict()
            except Exception as exc:
                part_path.unlink(missing_ok=True)
                shutil.rmtree(staging_dir, ignore_errors=True)
                self.status.state = "error"
                self.status.progress = 0.0
                self.status.error = str(exc)
                self.status.message = f"Update failed: {exc}"
                await self._emit()
                raise
