"""Security & session-store safety regression tests (Issues #51, #52)."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import io
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shared.schemas import InspectionCase, StageAData

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKER_DIR = REPO_ROOT / "inference-worker"
HUB_DIR = REPO_ROOT / "local-hub"


def _load_worker_modules() -> tuple[Any, Any]:
    pkg_name = "inference_worker_sec_test_pkg"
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


def _load_hub_modules() -> tuple[Any, Any, Any, Any]:
    pkg_name = "local_hub_sec_test_pkg"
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
        importlib.import_module(f"{pkg_name}.config"),
        importlib.import_module(f"{pkg_name}.store"),
        importlib.import_module(f"{pkg_name}.ingestion"),
        importlib.import_module(f"{pkg_name}.main"),
    )


class _DummyVision:
    async def is_healthy(self) -> bool:
        return True

    async def generate_json(self, prompt: str, images_png: list[bytes]) -> dict[str, Any]:
        return {"kind": "Unknown", "confidence": 0.5}


def test_worker_large_upload_never_spills_to_temp_and_enforces_25mb_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uploading >1 MB keeps data strictly in RAM (zero %TEMP% files) & >25 MB returns 413."""
    isolated_tmp = tmp_path / "isolated_tmp"
    isolated_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(isolated_tmp))
    monkeypatch.setenv("TEMP", str(isolated_tmp))
    monkeypatch.setenv("TMP", str(isolated_tmp))

    cfg_mod, main_mod = _load_worker_modules()
    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(auth_token="sec-token", page_log_enabled=False),
        vision_client=_DummyVision(),
    )
    client = TestClient(app)

    # 1.5 MB upload > Starlette's default 1 MB spool threshold
    big_bytes = b"\x89PNG\r\n\x1a\n" + os.urandom(1_600_000)
    resp = client.post(
        "/v1/classify",
        headers={"Authorization": "Bearer sec-token"},
        files={"file": ("big.png", io.BytesIO(big_bytes), "image/png")},
    )
    assert resp.status_code == 200
    assert list(isolated_tmp.rglob("*")) == []

    # Content-Length over 25 MB rejected before parsing
    over = client.post(
        "/v1/classify",
        headers={"Authorization": "Bearer sec-token", "Content-Length": str(26 * 1024 * 1024)},
        content=b"tiny",
    )
    assert over.status_code == 413


def test_hub_origin_guard_csrf_asset_isolation_and_token_masking(tmp_path: Path) -> None:
    cfg_mod, store_mod, _, hub_main = _load_hub_modules()

    assert hub_main.is_trusted_origin(None) is True
    assert hub_main.is_trusted_origin("http://127.0.0.1:47821") is True
    assert hub_main.is_trusted_origin("http://localhost:5173") is True
    assert hub_main.is_trusted_origin("chrome-extension://abcdef") is True
    assert hub_main.is_trusted_origin("edge-extension://abcdef") is True
    # Prefix bypass attacks MUST be blocked
    assert hub_main.is_trusted_origin("http://localhost.evil.com") is False
    assert hub_main.is_trusted_origin("http://127.0.0.1.evil.com") is False
    assert hub_main.is_trusted_origin("https://evil.com") is False

    app = hub_main.create_hub_app(data_dir=tmp_path / "hub")
    store = app.state.store
    store.save_hub_config(cfg_mod.HubConfig(worker_auth_token="REAL_4080_SECRET"))
    store.upsert_case(InspectionCase(case_id="case-1", stage="stage_a", stage_a=StageAData()))

    with TestClient(app) as client:
        # Evil origin blocked on HTTP
        bad = client.get("/api/state", headers={"Origin": "http://localhost.evil.com"})
        assert bad.status_code == 403

        # Trusted browser origin mutating without X-Jeff-Client header blocked (CSRF guard)
        csrf = client.post(
            "/api/session/purge",
            headers={"Origin": "http://127.0.0.1:47821"},
        )
        assert csrf.status_code == 403

        # state.json MUST NOT be served via /api/assets
        assert client.get("/api/assets/state.json").status_code == 404

        # worker_auth_token masked in /api/state and preserved when saved back masked
        state = client.get("/api/state").json()
        assert state["hub_config"]["worker_auth_token"] == "__MASKED__"
        assert "REAL_4080_SECRET" not in str(state)
        assert "local_token" not in state

        saved = client.put(
            "/api/config/hub",
            headers={"Origin": "http://127.0.0.1:47821", "X-Jeff-Client": "1"},
            json={**state["hub_config"], "worker_url": "http://192.168.1.200:47822"},
        )
        assert saved.status_code == 200
        assert saved.json()["worker_auth_token"] == "__MASKED__"
        assert store.load_hub_config().worker_auth_token == "REAL_4080_SECRET"


def test_store_path_traversal_blocked_and_concurrent_atomic_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, store_mod, _, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "data")
    sentinel = store.config_dir / "keep.txt"
    sentinel.write_text("safe", encoding="utf-8")

    # Path traversal blocked on wipe_case, wipe_receipt, save_asset_bytes
    assert store.wipe_case("..\\..\\config") is False
    assert store.wipe_case("C:\\Windows\\Temp") is False
    assert store.wipe_receipt("../config") is False
    assert sentinel.exists()

    with pytest.raises(ValueError):
        store.save_asset_bytes("../session_evil/pwn.png", b"bad")
    with pytest.raises(ValueError):
        store.save_asset_bytes("cases/..\\..\\config\\pwn.png", b"bad")

    # Concurrent upsert/wipe/load stress test
    errors: list[Exception] = []

    def _worker(tid: int) -> None:
        try:
            for i in range(15):
                cid = f"case-{tid}-{i}"
                c = InspectionCase(case_id=cid, stage="stage_a", stage_a=StageAData())
                store.upsert_case(c)
                _ = store.list_cases_snapshot()
                if i % 2 == 0:
                    store.wipe_case(cid)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []

    # Corrupt hub-config recovers gracefully to 7-day (168h) default (#85)
    monkeypatch.delenv("HUB_SESSION_RETENTION_HOURS", raising=False)
    store.hub_config_path.write_text("{truncated json", encoding="utf-8")
    recovered = store.load_hub_config()
    assert recovered.session_retention_hours == 168


def test_failed_ingestion_cleans_up_orphaned_pii_files(tmp_path: Path) -> None:
    _, store_mod, ing_mod, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "data")

    class FailingWorker:
        async def check_health(self) -> bool:
            return True

        async def extract_page(self, png_bytes: bytes, kind_hint: Any = None) -> dict[str, Any]:
            raise RuntimeError("Worker 500 boom")

    from PIL import Image

    img = Image.new("RGB", (200, 200), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    pipeline = ing_mod.IngestionPipeline(store=store, worker_client=FailingWorker())
    with pytest.raises(RuntimeError, match="Worker 500 boom"):
        asyncio.run(pipeline.ingest_single_case([("secret_scan.png", buf.getvalue())]))

    cases_dir = store.session_dir / "cases"
    leftovers = list(cases_dir.rglob("*")) if cases_dir.exists() else []
    assert leftovers == [], f"Orphaned PII files remained: {leftovers}"


def test_local_hub_sets_no_store_headers_and_lazy_imports_numpy(tmp_path: Path) -> None:
    """Enforce Cache-Control: no-store on /api/* (persistent WebView2 cache) & lazy numpy (#75)."""
    import subprocess

    _, store_mod, _, main_mod = _load_hub_modules()
    app = main_mod.create_hub_app(data_dir=tmp_path / "data")
    store = app.state.store
    store.save_asset_bytes("cases/case-1/crops/vin.png", b"\x89PNG\r\n\x1a\n")

    client = TestClient(app)
    for url in ("/api/state", "/api/health", "/api/assets/cases/case-1/crops/vin.png"):
        resp = client.get(url)
        assert resp.status_code == 200
        assert "no-store" in resp.headers.get("cache-control", "").lower()
        assert resp.headers.get("pragma", "").lower() == "no-cache"

    hub_init = str(HUB_DIR / "app" / "__init__.py")
    hub_app_dir = str(HUB_DIR / "app")
    lazy_data_dir = str(tmp_path / "lazy")
    script = (
        "import importlib, importlib.util, pathlib, sys; "
        f"sys.path.insert(0, {str(REPO_ROOT)!r}); "
        f"spec = importlib.util.spec_from_file_location('lh_lazy', {hub_init!r}, "
        f"submodule_search_locations=[{hub_app_dir!r}]); "
        "mod = importlib.util.module_from_spec(spec); sys.modules['lh_lazy'] = mod; "
        "spec.loader.exec_module(mod); "
        "main_mod = importlib.import_module('lh_lazy.main'); "
        f"main_mod.create_hub_app(data_dir=pathlib.Path({lazy_data_dir!r})); "
        "assert 'numpy' not in sys.modules, 'numpy was eagerly imported on Local Hub startup'"
    )
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr or res.stdout
