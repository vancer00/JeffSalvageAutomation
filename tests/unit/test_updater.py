"""Unit & PowerShell swap/rollback tests for the 100% LAN self-updater (Issue #48)."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import subprocess
import sys
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shared.version import APP_VERSION, is_newer_version, normalize_version, parse_semver

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKER_DIR = REPO_ROOT / "inference-worker"
HUB_DIR = REPO_ROOT / "local-hub"


def _load_worker_modules() -> tuple[Any, Any]:
    pkg_name = "inference_worker_updater_test_pkg"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            WORKER_DIR / "app" / "__init__.py",
            submodule_search_locations=[str(WORKER_DIR / "app")],
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)
    return (
        importlib.import_module(f"{pkg_name}.config"),
        importlib.import_module(f"{pkg_name}.main"),
    )


def _load_hub_modules() -> tuple[Any, Any, Any]:
    pkg_name = "local_hub_updater_test_pkg"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            HUB_DIR / "app" / "__init__.py",
            submodule_search_locations=[str(HUB_DIR / "app")],
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)
    return (
        importlib.import_module(f"{pkg_name}.store"),
        importlib.import_module(f"{pkg_name}.updater"),
        importlib.import_module(f"{pkg_name}.main"),
    )


class _DummyVision:
    async def is_healthy(self) -> bool:
        return True

    async def generate_json(self, prompt: str, images_png: list[bytes]) -> dict[str, Any]:
        return {}


class _DummyWorker:
    async def check_health(self) -> bool:
        return True

    async def extract_page(self, png_bytes: bytes, kind_hint: Any = None) -> dict[str, Any]:
        return {"kind": "Unknown", "fields": {}}


def _make_valid_bundle_zip(path: Path, version: str = "1.0.9") -> str:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("JeffAutomation.exe", f"FAKE-EXE-{version}".encode())
        zf.writestr("_internal/app.dll", f"FAKE-DLL-{version}".encode())
        zf.writestr("QUICKSTART-JEFF.md", f"# Quickstart {version}\n".encode())
        zf.writestr(
            "browser-extension/manifest.json",
            json.dumps({"manifest_version": 3, "name": "Test", "version": version}).encode(),
        )
        zf.writestr(
            f"browser-extension/sidepanel/assets/index-{version}.js",
            b"console.log('new');",
        )
    return hashlib.sha256(path.read_bytes()).hexdigest().lower()


class _MockUpdateTransport:
    def __init__(self, manifest: dict[str, Any], zip_bytes: bytes = b"") -> None:
        self._manifest = manifest
        self._zip_bytes = zip_bytes

    async def fetch_latest_manifest(self) -> dict[str, Any]:
        return dict(self._manifest)

    async def download_package(
        self,
        dest_path: Path,
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> str:
        dest_path.write_bytes(self._zip_bytes)
        if on_progress:
            await on_progress(len(self._zip_bytes), len(self._zip_bytes))
        return hashlib.sha256(self._zip_bytes).hexdigest().lower()


def test_semver_helpers() -> None:
    assert normalize_version("  v1.0.8 ") == "1.0.8"
    assert parse_semver("1.0.10") == (1, 0, 10)
    assert parse_semver("V1.0.9") == (1, 0, 9)
    assert is_newer_version("1.0.10", "1.0.9") is True
    assert is_newer_version("v1.0.8", "1.0.7") is True
    assert is_newer_version("1.0.7", "1.0.7") is False
    assert is_newer_version("1.0.6", "1.0.7") is False
    assert is_newer_version("not-a-version", "1.0.7") is False
    with pytest.raises(ValueError):
        parse_semver("1.0")


def test_worker_update_routes_auth_and_serving(tmp_path: Path) -> None:
    cfg_mod, main_mod = _load_worker_modules()
    releases_dir = tmp_path / "releases"
    releases_dir.mkdir()

    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(
            auth_token="lan-secret", releases_dir=releases_dir, page_log_enabled=False
        ),
        vision_client=_DummyVision(),
    )
    client = TestClient(app)

    # /health reports canonical APP_VERSION
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["version"] == APP_VERSION

    # Auth required
    assert client.get("/v1/updates/latest").status_code == 401
    assert client.get("/v1/updates/download").status_code == 401
    assert (
        client.get("/v1/updates/latest", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )

    hdrs = {"Authorization": "Bearer lan-secret"}
    # Empty releases dir -> available: false, download -> 404
    assert client.get("/v1/updates/latest", headers=hdrs).json() == {"available": False}
    assert client.get("/v1/updates/download", headers=hdrs).status_code == 404

    # Publish valid bundle
    zip_path = releases_dir / "JeffAutomation-OptiPlex.zip"
    sha = _make_valid_bundle_zip(zip_path, version="1.0.9")
    manifest = {
        "version": "1.0.9",
        "filename": "JeffAutomation-OptiPlex.zip",
        "sha256": sha,
        "size_bytes": zip_path.stat().st_size,
        "built_at": "2026-12-17T23:00:00-05:00",
        "notes": "Test release",
    }
    (releases_dir / "update-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    latest = client.get("/v1/updates/latest", headers=hdrs)
    assert latest.status_code == 200
    body = latest.json()
    assert body["available"] is True
    assert body["version"] == "1.0.9"
    assert body["sha256"] == sha
    assert body["notes"] == "Test release"

    dl = client.get("/v1/updates/download", headers=hdrs)
    assert dl.status_code == 200
    assert dl.headers["x-update-version"] == "1.0.9"
    assert dl.headers["x-update-sha256"] == sha
    assert dl.content == zip_path.read_bytes()

    # Path traversal blocked
    (tmp_path / "secret.txt").write_text("TOP SECRET", encoding="utf-8")
    bad_manifest = dict(manifest, filename="../secret.txt", size_bytes=10)
    (releases_dir / "update-manifest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
    assert client.get("/v1/updates/latest", headers=hdrs).json() == {"available": False}
    assert client.get("/v1/updates/download", headers=hdrs).status_code == 404


def test_update_manager_guards_and_verification(tmp_path: Path) -> None:
    store_mod, updater_mod, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "data")
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    zip_path = tmp_path / "pkg.zip"
    sha = _make_valid_bundle_zip(zip_path, version="1.0.9")
    zip_bytes = zip_path.read_bytes()

    manifest = {
        "available": True,
        "version": "1.0.9",
        "filename": "JeffAutomation-OptiPlex.zip",
        "sha256": sha,
        "size_bytes": len(zip_bytes),
        "notes": "Bug fixes",
    }

    import asyncio

    # 1. Non-frozen dev mode blocks apply
    mgr_dev = updater_mod.UpdateManager(
        store=store,
        transport=_MockUpdateTransport(manifest, zip_bytes),
        current_version="1.0.7",
        is_frozen=False,
        install_dir=install_dir,
    )
    st = asyncio.run(mgr_dev.check_for_updates(force=True))
    assert st["state"] == "available"
    assert st["supported"] is False
    with pytest.raises(ValueError, match="packaged"):
        asyncio.run(mgr_dev.apply_update())

    # 2. Active extraction blocks apply
    mgr_busy = updater_mod.UpdateManager(
        store=store,
        transport=_MockUpdateTransport(manifest, zip_bytes),
        has_active_extractions=lambda: True,
        current_version="1.0.7",
        is_frozen=True,
        install_dir=install_dir,
    )
    asyncio.run(mgr_busy.check_for_updates(force=True))
    with pytest.raises(RuntimeError, match="active document extractions"):
        asyncio.run(mgr_busy.apply_update())

    # 3. SHA-256 mismatch fails and cleans up .part
    bad_manifest = dict(manifest, sha256="0" * 64)
    mgr_bad_sha = updater_mod.UpdateManager(
        store=store,
        transport=_MockUpdateTransport(bad_manifest, zip_bytes),
        current_version="1.0.7",
        is_frozen=True,
        install_dir=install_dir,
    )
    asyncio.run(mgr_bad_sha.check_for_updates(force=True))
    with pytest.raises(ValueError, match="SHA-256"):
        asyncio.run(mgr_bad_sha.apply_update())
    assert not (mgr_bad_sha.updates_dir / "download.zip.part").exists()

    # 4. Zip-slip archive rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escaped.txt", b"pwned")
    evil_bytes = evil_zip.read_bytes()
    evil_manifest = dict(
        manifest,
        sha256=hashlib.sha256(evil_bytes).hexdigest(),
        size_bytes=len(evil_bytes),
    )
    mgr_evil = updater_mod.UpdateManager(
        store=store,
        transport=_MockUpdateTransport(evil_manifest, evil_bytes),
        current_version="1.0.7",
        is_frozen=True,
        install_dir=install_dir,
    )
    asyncio.run(mgr_evil.check_for_updates(force=True))
    with pytest.raises(ValueError, match="Zip-slip"):
        asyncio.run(mgr_evil.apply_update())
    assert not (tmp_path / "escaped.txt").exists()

    # 5. Happy path stages bundle and spawns swapper
    spawned: list[dict[str, Any]] = []
    mgr_ok = updater_mod.UpdateManager(
        store=store,
        transport=_MockUpdateTransport(manifest, zip_bytes),
        current_version="1.0.7",
        is_frozen=True,
        install_dir=install_dir,
        spawn_swapper=lambda **kw: spawned.append(kw),
    )
    asyncio.run(mgr_ok.check_for_updates(force=True))
    res = asyncio.run(mgr_ok.apply_update())
    assert res["state"] == "applying"
    assert len(spawned) == 1
    assert spawned[0]["from_version"] == "1.0.7"
    assert spawned[0]["to_version"] == "1.0.9"
    assert spawned[0]["script_path"].is_file()
    assert (spawned[0]["staging_dir"] / "JeffAutomation.exe").is_file()


def test_update_manager_startup_markers_and_ack(tmp_path: Path) -> None:
    import asyncio

    store_mod, updater_mod, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "data")
    upd_dir = store.data_dir / "updates"
    upd_dir.mkdir(parents=True)
    (upd_dir / "just-updated.json").write_text(
        json.dumps({"from": "1.0.7", "to": "1.0.8"}), encoding="utf-8"
    )
    (upd_dir / "update-failed.txt").write_text("Rollback occurred", encoding="utf-8")

    mgr = updater_mod.UpdateManager(store=store, current_version="1.0.8", is_frozen=True)
    assert mgr.status.just_updated_from == "1.0.7"
    assert mgr.status.last_error == "Rollback occurred"
    assert not (upd_dir / "just-updated.json").exists()
    assert not (upd_dir / "update-failed.txt").exists()

    asyncio.run(mgr.ack_notices())
    assert mgr.status.just_updated_from == ""
    assert mgr.status.last_error == ""


def test_hub_update_endpoints_exposed(tmp_path: Path) -> None:
    _, _, hub_main = _load_hub_modules()
    manifest = {"available": True, "version": "9.9.9", "sha256": "a" * 64, "notes": "Next"}
    app = hub_main.create_hub_app(
        data_dir=tmp_path / "hub",
        worker_client=_DummyWorker(),
        update_transport=_MockUpdateTransport(manifest),
        updater_is_frozen=False,
    )
    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["app_version"] == APP_VERSION
        chk = client.post("/api/updates/check")
        assert chk.status_code == 200
        assert chk.json()["state"] == "available"
        assert chk.json()["latest_version"] == "9.9.9"
        st = client.get("/api/updates/status").json()
        assert st["latest_version"] == "9.9.9"
        # Non-frozen -> 400 on apply
        assert client.post("/api/updates/apply").status_code == 400


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell swapper runs on Windows")
def test_powershell_swapper_clean_swap_and_rollback(tmp_path: Path) -> None:
    _, updater_mod, _ = _load_hub_modules()
    updates_dir = tmp_path / "updates"
    script_path = updater_mod.write_swapper_script(updates_dir)

    # Set up existing install dir
    install_dir = tmp_path / "install"
    (install_dir / "_internal").mkdir(parents=True)
    (install_dir / "browser-extension" / "sidepanel" / "assets").mkdir(parents=True)
    (install_dir / "JeffAutomation.exe").write_text("OLD-EXE", encoding="utf-8")
    (install_dir / "_internal" / "app.dll").write_text("OLD-DLL", encoding="utf-8")
    (install_dir / "browser-extension" / "manifest.json").write_text('{"version":"1.0.7"}')
    (install_dir / "browser-extension" / "sidepanel" / "assets" / "index-OLD.js").write_text("old")
    (install_dir / "my-notes.txt").write_text("keep-me", encoding="utf-8")

    # 1. Clean swap
    staging_ok = updates_dir / "staging" / "1.0.8"
    (staging_ok / "_internal").mkdir(parents=True)
    (staging_ok / "browser-extension" / "sidepanel" / "assets").mkdir(parents=True)
    (staging_ok / "JeffAutomation.exe").write_text("NEW-EXE", encoding="utf-8")
    (staging_ok / "_internal" / "app.dll").write_text("NEW-DLL", encoding="utf-8")
    (staging_ok / "browser-extension" / "manifest.json").write_text('{"version":"1.0.8"}')
    (staging_ok / "browser-extension" / "sidepanel" / "assets" / "index-NEW.js").write_text("new")

    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-WaitPid",
            "0",
            "-InstallDir",
            str(install_dir),
            "-StagingDir",
            str(staging_ok),
            "-UpdatesDir",
            str(updates_dir),
            "-FromVersion",
            "1.0.7",
            "-ToVersion",
            "1.0.8",
            "-SkipRelaunch",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert (install_dir / "JeffAutomation.exe").read_text(encoding="utf-8") == "NEW-EXE"
    assert (install_dir / "_internal" / "app.dll").read_text(encoding="utf-8") == "NEW-DLL"
    assert (install_dir / "my-notes.txt").read_text(encoding="utf-8") == "keep-me"
    ext_assets = install_dir / "browser-extension" / "sidepanel" / "assets"
    assert not (ext_assets / "index-OLD.js").exists()
    assert (ext_assets / "index-NEW.js").exists()
    assert not (install_dir / "_update_backup").exists()
    assert (updates_dir / "just-updated.json").is_file()

    # 2. Forced-failure rollback (missing JeffAutomation.exe in staging)
    staging_bad = updates_dir / "staging" / "1.0.9"
    (staging_bad / "_internal").mkdir(parents=True)
    (staging_bad / "_internal" / "app.dll").write_text("BROKEN-DLL", encoding="utf-8")

    proc_fail = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-WaitPid",
            "0",
            "-InstallDir",
            str(install_dir),
            "-StagingDir",
            str(staging_bad),
            "-UpdatesDir",
            str(updates_dir),
            "-FromVersion",
            "1.0.8",
            "-ToVersion",
            "1.0.9",
            "-SkipRelaunch",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fail.returncode != 0
    assert (install_dir / "JeffAutomation.exe").read_text(encoding="utf-8") == "NEW-EXE"
    assert (install_dir / "_internal" / "app.dll").read_text(encoding="utf-8") == "NEW-DLL"
    assert not (install_dir / "_internal" / "_internal").exists()
    assert not (updates_dir / "staging").exists()
    assert (updates_dir / "update-failed.txt").is_file()


def test_updater_boot_time_check_and_fresh_manifest_recheck(tmp_path: Path) -> None:
    """Ensure checks run immediately on boot (< 600s) and apply re-fetches manifest (#53)."""
    import asyncio

    store_mod, updater_mod, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "data")
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    zip_v9 = tmp_path / "v9.zip"
    sha_v9 = _make_valid_bundle_zip(zip_v9, version="1.0.9")
    zip_v10 = tmp_path / "v10.zip"
    sha_v10 = _make_valid_bundle_zip(zip_v10, version="1.0.10")

    class ShiftingTransport:
        def __init__(self) -> None:
            self.step = 0

        async def fetch_latest_manifest(self) -> dict[str, Any]:
            self.step += 1
            if self.step == 1:
                return {
                    "available": True,
                    "version": "1.0.9",
                    "sha256": sha_v9,
                    "size_bytes": zip_v9.stat().st_size,
                }
            return {
                "available": True,
                "version": "1.0.10",
                "sha256": sha_v10,
                "size_bytes": zip_v10.stat().st_size,
            }

        async def download_package(
            self,
            dest_path: Path,
            on_progress: Callable[[int, int], Awaitable[None]] | None = None,
        ) -> str:
            data = zip_v10.read_bytes()
            dest_path.write_bytes(data)
            return sha_v10

    menu_refreshes: list[bool] = []
    spawned: list[dict[str, Any]] = []
    mgr = updater_mod.UpdateManager(
        store=store,
        transport=ShiftingTransport(),
        current_version="1.0.8",
        is_frozen=True,
        install_dir=install_dir,
        spawn_swapper=lambda **kw: spawned.append(kw),
    )
    mgr.set_menu_refresh_callback(lambda: menu_refreshes.append(True))

    # Even with min_interval_seconds=600, first check MUST run (no boot-time skip)
    st = asyncio.run(mgr.check_for_updates(force=False, min_interval_seconds=600))
    assert st["state"] == "available"
    assert st["latest_version"] == "1.0.9"
    assert len(menu_refreshes) >= 1

    # apply_update re-fetches latest manifest (v1.0.10) instead of failing against cached v1.0.9 sha
    res = asyncio.run(mgr.apply_update())
    assert res["state"] == "applying"
    assert res["latest_version"] == "1.0.10"
    assert spawned[0]["to_version"] == "1.0.10"


def test_worker_config_blank_env_and_stripped_token(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_mod, _ = _load_worker_modules()
    monkeypatch.setenv("WORKER_PORT", "")
    monkeypatch.setenv("OLLAMA_TIMEOUT_SECONDS", "   ")
    monkeypatch.setenv("WORKER_LOG_RETENTION_DAYS", "")
    monkeypatch.setenv("WORKER_SLOW_PAGE_MS", "")
    monkeypatch.setenv("INFERENCE_AUTH_TOKEN", "  trimmed-secret  ")
    cfg = cfg_mod.WorkerSettings.from_env()
    assert cfg.worker_port == 47822
    assert cfg.ollama_timeout_seconds == 120.0
    assert cfg.page_log_retention_days == 30
    assert cfg.slow_page_ms == 10000
    assert cfg.auth_token == "trimmed-secret"
