"""Unit tests for 4080 PII-free page logging (#46) & loopback-only /monitor (#47)."""

from __future__ import annotations

import asyncio
import csv
import importlib
import importlib.util
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKER_DIR = REPO_ROOT / "inference-worker"


def _load_worker_modules() -> tuple[Any, Any, Any, Any, Any]:
    pkg_name = "inference_worker_monitor_test_pkg"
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
        importlib.import_module(f"{pkg_name}.page_logger"),
        importlib.import_module(f"{pkg_name}.ollama_client"),
        importlib.import_module(f"{pkg_name}.monitor"),
        importlib.import_module(f"{pkg_name}.main"),
    )


def _sample_png() -> bytes:
    img = Image.new("RGB", (320, 400), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_page_logger_writes_jsonl_csv_and_sanitizes_fields(tmp_path: Path) -> None:
    _, logger_mod, _, _, _ = _load_worker_modules()
    est = timezone(timedelta(hours=-5))
    fixed_dt = datetime(2026, 12, 19, 20, 15, 0, tzinfo=est)
    log_dir = tmp_path / "logs"

    logger = logger_mod.PageActivityLogger(
        log_dir,
        enabled=True,
        log_format="both",
        retention_days=30,
        slow_page_ms=5000,
        clock=lambda: fixed_dt,
    )

    rec = logger.log_page(
        endpoint="/v1/extract-page",
        status="ok",
        http_status=200,
        duration_ms=6200.4,
        image_bytes=123456,
        model="qwen3-vl:4b-instruct",
        job_id="case-a1b2c3d4",
        kind="TR-13A_P1",
        kind_hint="TR-13A_P1",
        classification_confidence=1.0,
        pass2_rereads=["vin", "INVALID_PII_FIELD"],
        ollama_calls=2,
        ollama_load_ms=850,
        ollama_eval_ms=4900,
        prompt_tokens=900,
        eval_tokens=210,
        json_parse_failed=False,
    )
    assert rec["timestamp"] == "2026-12-19T20:15:00-05:00"
    assert rec["job_id"] == "case-a1b2c3d4"
    assert rec["slow_page"] is True
    assert rec["pass2_rereads"] == ["vin"]

    # Rejects PII in job_id and raw error messages in error_type
    bad_rec = logger.log_page(
        endpoint="/v1/extract-page",
        status="error",
        http_status=500,
        duration_ms=100,
        image_bytes=50,
        model="qwen3-vl:4b-instruct",
        job_id="John Doe 123 Main St",
        error_type="ValueError: sensitive payload",
    )
    assert bad_rec["job_id"] == ""
    assert bad_rec["error_type"] == ""

    jsonl_path = log_dir / "pages-2026-12-19.jsonl"
    csv_path = log_dir / "pages-2026-12-19.csv"
    assert jsonl_path.is_file()
    assert csv_path.is_file()

    lines = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["ollama_load_ms"] == 850

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == list(logger_mod.PAGE_CSV_COLUMNS)
    assert len(rows) == 3
    assert rows[1][2] == "case-a1b2c3d4"
    assert rows[1][8] == "vin"
    assert rows[1][10] == "true"

    # Server events: client_ip ONLY on auth_failure
    ev_start = logger.log_server_event("startup", version="1.0.8", client_ip="192.168.1.99")
    assert "client_ip" not in ev_start
    ev_auth = logger.log_server_event(
        "auth_failure",
        endpoint="/v1/extract-page",
        reason="invalid_bearer_token",
        client_ip="192.168.1.99",
    )
    assert ev_auth["client_ip"] == "192.168.1.99"

    # Watchdog exit/restart events are allowlisted and PII-free (#81)
    ev_exit = logger.log_server_event(
        "worker_exit",
        exit_code=1,
        reason="unexpected_exit",
        client_ip="192.168.1.99",
    )
    assert ev_exit["event"] == "worker_exit"
    assert ev_exit["exit_code"] == 1
    assert "client_ip" not in ev_exit
    ev_restart = logger.log_server_event(
        "worker_restart",
        exit_code=1,
        restart_delay_s=5,
        reason="watchdog_backoff",
    )
    assert ev_restart["event"] == "worker_restart"
    assert ev_restart["restart_delay_s"] == 5


def test_page_logger_retention_and_disabled(tmp_path: Path) -> None:
    _, logger_mod, _, _, _ = _load_worker_modules()
    est = timezone(timedelta(hours=-5))
    today = datetime(2026, 12, 19, 12, 0, 0, tzinfo=est)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()

    # Pre-seed old (40d ago) and recent (5d ago) files
    old_jsonl = log_dir / "pages-2026-11-01.jsonl"
    old_csv = log_dir / "pages-2026-11-01.csv"
    old_srv = log_dir / "server-2026-11-01.jsonl"
    recent_jsonl = log_dir / "pages-2026-12-14.jsonl"
    for p in (old_jsonl, old_csv, old_srv, recent_jsonl):
        p.write_text("{}\n", encoding="utf-8")

    # retention_days=0 keeps everything
    logger_keep = logger_mod.PageActivityLogger(
        log_dir, enabled=True, retention_days=0, clock=lambda: today
    )
    assert logger_keep.prune_old_logs() == 0
    assert old_jsonl.exists()

    # retention_days=30 prunes old files on explicit prune/lifespan (not during __init__)
    logger_30 = logger_mod.PageActivityLogger(
        log_dir, enabled=True, retention_days=30, clock=lambda: today
    )
    assert old_jsonl.exists()
    assert logger_30.prune_old_logs() == 3
    assert not old_jsonl.exists()
    assert not old_csv.exists()
    assert not old_srv.exists()
    assert recent_jsonl.exists()
    assert logger_30.prune_old_logs() == 0

    # Disabled logger writes zero files
    dis_dir = tmp_path / "disabled_logs"
    logger_off = logger_mod.PageActivityLogger(dis_dir, enabled=False, clock=lambda: today)
    logger_off.log_page(
        endpoint="/v1/extract-page",
        status="ok",
        http_status=200,
        duration_ms=50,
        image_bytes=10,
        model="m",
    )
    assert not dis_dir.exists()


def test_ollama_parse_status_and_concurrent_telemetry() -> None:
    _, _, ollama_mod, _, _ = _load_worker_modules()

    parsed, failed = ollama_mod.parse_model_json_with_status('```json\n{"kind":"TR-13B"}\n```')
    assert parsed == {"kind": "TR-13B"}
    assert failed is False

    parsed_bad, failed_bad = ollama_mod.parse_model_json_with_status("not valid json at all")
    assert parsed_bad == {}
    assert failed_bad is True

    parsed_empty, failed_empty = ollama_mod.parse_model_json_with_status("   ")
    assert parsed_empty == {}
    assert failed_empty is True

    async def _task(load_ns: int, parse_fail: bool) -> Any:
        with ollama_mod.capture_ollama_telemetry() as tel:
            await asyncio.sleep(0.01)
            tel.record_response(
                {
                    "load_duration": load_ns,
                    "prompt_eval_duration": 100_000_000,
                    "eval_duration": 200_000_000,
                    "prompt_eval_count": 50,
                    "eval_count": 25,
                },
                parse_failed=parse_fail,
            )
            return tel

    async def _run_both() -> tuple[Any, Any]:
        return await asyncio.gather(_task(500_000_000, False), _task(0, True))

    t1, t2 = asyncio.run(_run_both())
    assert t1.load_ms == 500 and t1.json_parse_failed is False
    assert t2.load_ms == 0 and t2.json_parse_failed is True


def test_monitor_loopback_guard_and_api_endpoints(tmp_path: Path) -> None:
    cfg_mod, _, ollama_mod, _, main_mod = _load_worker_modules()
    log_dir = tmp_path / "logs"

    class MockMonitorVision:
        def __init__(self) -> None:
            self.healthy = True
            self.vram_loaded = True

        async def is_healthy(self) -> bool:
            return self.healthy

        async def get_vram_status(self) -> dict[str, Any]:
            if not self.healthy:
                return {"reachable": False, "loaded": False, "models": []}
            if self.vram_loaded:
                return {
                    "reachable": True,
                    "loaded": True,
                    "models": [
                        {
                            "name": "qwen3-vl:4b-instruct",
                            "size_vram_mb": 4120.5,
                            "expires_at": "2026-12-19T20:25:00Z",
                        }
                    ],
                }
            return {"reachable": True, "loaded": False, "models": []}

        async def generate_json(
            self,
            prompt: str,
            images_png: list[bytes],
            *,
            model: str | None = None,
        ) -> dict[str, Any]:
            acc = ollama_mod._active_telemetry.get()
            if acc is not None:
                acc.record_response(
                    {
                        "load_duration": 400_000_000,
                        "prompt_eval_duration": 200_000_000,
                        "eval_duration": 300_000_000,
                        "prompt_eval_count": 100,
                        "eval_count": 40,
                    },
                    parse_failed=False,
                    model=model or "qwen3-vl:4b-instruct",
                )
            return {"seller": "Ace Parts", "parts": [], "donor_vins": []}

    vision = MockMonitorVision()
    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(
            auth_token="mon-token",
            page_log_enabled=True,
            page_log_dir=log_dir,
            page_log_format="both",
        ),
        vision_client=vision,
    )

    # 1. LAN IP is strictly blocked (403) on /monitor and /monitor/api/*
    lan_client = TestClient(app, client=("192.168.1.50", 54321))
    assert lan_client.get("/monitor", headers={"host": "192.168.1.249:47822"}).status_code == 403
    assert (
        lan_client.get(
            "/monitor/api/status",
            headers={"Authorization": "Bearer mon-token", "host": "127.0.0.1:47822"},
        ).status_code
        == 403
    )

    # Trigger an auth failure from LAN IP and verify it is logged in server-*.jsonl
    assert (
        lan_client.post(
            "/v1/extract-page",
            headers={"Authorization": "Bearer wrong"},
            files={"file": ("p.png", _sample_png(), "image/png")},
        ).status_code
        == 401
    )

    # 2. Loopback client succeeds, but proxy headers or non-loopback Host are rejected
    with TestClient(app, client=("127.0.0.1", 54321)) as local_client:
        assert (
            local_client.get(
                "/monitor/api/status",
                headers={"host": "127.0.0.1:47822", "X-Forwarded-For": "10.0.0.5"},
            ).status_code
            == 403
        )
        assert (
            local_client.get(
                "/monitor/api/status",
                headers={"host": "192.168.1.249:47822"},
            ).status_code
            == 403
        )

        # Process 2 pages with X-Job-Id
        png = _sample_png()
        for _ in range(2):
            r = local_client.post(
                "/v1/extract-page",
                headers={"Authorization": "Bearer mon-token", "X-Job-Id": "case-deadbeef"},
                files={"file": ("p.png", png, "image/png")},
                data={"kind_hint": "Receipt"},
            )
            assert r.status_code == 200

        # Trigger Ollama status transition
        assert local_client.get("/health").json()["ollama_reachable"] is True
        vision.healthy = False
        assert local_client.get("/health").json()["ollama_reachable"] is False
        vision.healthy = True

        hdr = {"host": "127.0.0.1:47822"}
        html = local_client.get("/monitor", headers=hdr)
        assert html.status_code == 200
        assert "JeffAutomation 4080 Server Monitor" in html.text

        st = local_client.get("/monitor/api/status", headers=hdr).json()
        assert st["ollama_reachable"] is True
        assert st["vram"]["loaded"] is True
        assert st["vram"]["models"][0]["size_vram_mb"] == 4120.5
        assert st["in_flight_pages"] == 0

        summ = local_client.get("/monitor/api/summary?days=7", headers=hdr).json()
        assert summ["total_pages"] == 2
        assert summ["unique_jobs"] == 1
        assert summ["by_kind"]["Receipt"] == 2
        assert summ["cold_load_count"] == 2
        assert summ["error_count"] == 0

        pages = local_client.get(
            "/monitor/api/pages?kind=Receipt&job_id=deadbeef", headers=hdr
        ).json()
        assert pages["total"] == 2
        assert pages["pages"][0]["job_id"] == "case-deadbeef"

        events = local_client.get("/monitor/api/events", headers=hdr).json()
        ev_names = {e["event"] for e in events["events"]}
        assert "startup" in ev_names
        assert "auth_failure" in ev_names
        assert "ollama_status_change" in ev_names

        csv_resp = local_client.get("/monitor/api/export.csv", headers=hdr)
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "case-deadbeef" in csv_resp.text


def test_monitor_csv_fallback_cold_load_threshold_and_corrupt_image_400(tmp_path: Path) -> None:
    """Verify CSV-only fallback, 400ms cold-load threshold, and clean HTTP 400 errors (#60)."""
    cfg_mod, _, _, _, main_mod = _load_worker_modules()
    log_dir = tmp_path / "csv_logs"

    class DummyVision:
        async def is_healthy(self) -> bool:
            return True

        async def get_vram_status(self) -> dict[str, Any]:
            return {"reachable": True, "loaded": False, "models": []}

        async def generate_json(
            self,
            _prompt: str,
            _images: list[bytes],
            *,
            model: str | None = None,
        ) -> dict[str, Any]:
            return {"kind": "TR-13B", "fields": {}}

    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(
            auth_token="mon-token",
            page_log_enabled=True,
            page_log_dir=log_dir,
            page_log_format="csv",
        ),
        vision_client=DummyVision(),
    )
    hdr = {"host": "127.0.0.1:47822"}
    with TestClient(app, client=("127.0.0.1", 54321)) as client:
        # Log 1 sub-threshold load (150ms) and 1 cold load (650ms) purely in CSV
        app.state.page_logger.log_page(
            endpoint="/v1/extract-page",
            status="ok",
            http_status=200,
            duration_ms=500,
            ollama_load_ms=150,
            image_bytes=123,
            model="m",
            kind="TR-13B",
            job_id="case-11111111",
        )
        app.state.page_logger.log_page(
            endpoint="/v1/extract-page",
            status="ok",
            http_status=200,
            duration_ms=1200,
            ollama_load_ms=650,
            image_bytes=123,
            model="m",
            kind="Receipt",
            job_id="case-22222222",
        )
        summ = client.get("/monitor/api/summary?days=1", headers=hdr).json()
        assert summ["total_pages"] == 2
        assert summ["cold_load_count"] == 1
        pages = client.get("/monitor/api/pages", headers=hdr).json()
        assert pages["total"] == 2
        assert len(pages["available_dates"]) == 1

        # Corrupt image bytes return clean HTTP 400 (not unhandled 500)
        bad_img = client.post(
            "/v1/extract-page",
            headers={"Authorization": "Bearer mon-token"},
            files={"file": ("corrupt.png", b"not-an-image", "image/png")},
            data={"kind_hint": "TR-13B"},
        )
        assert bad_img.status_code == 400
