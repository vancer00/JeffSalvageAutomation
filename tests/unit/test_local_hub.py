"""Integration tests for Local Hub: 24h purge, multi-PDF grouping, WoL & WebSocket sync (#8-#10)."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image

from shared.schemas import DocumentKind, InspectionCase, OfficerProfile, StageAData

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
HUB_DIR = REPO_ROOT / "local-hub"


def _load_hub_modules() -> tuple[Any, Any, Any]:
    pkg_name = "local_hub_pkg"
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

    store_mod = importlib.import_module(f"{pkg_name}.store")
    wol_mod = importlib.import_module(f"{pkg_name}.wol")
    main_mod = importlib.import_module(f"{pkg_name}.main")
    return store_mod, wol_mod, main_mod


def _make_pdf_bytes(text: str, page_count: int = 1) -> bytes:
    doc = pymupdf.open()
    for i in range(page_count):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 72), f"{text} - Page {i + 1}")
    data = doc.tobytes()
    doc.close()
    return data


class FakeWorkerClient:
    def __init__(self, responses: list[dict[str, Any]], online_after_calls: int = 0) -> None:
        self._responses = list(responses)
        self._online_after = online_after_calls
        self.health_checks = 0

    async def check_health(self) -> bool:
        self.health_checks += 1
        return self.health_checks > self._online_after

    async def extract_page(
        self, png_bytes: bytes, kind_hint: DocumentKind | None = None
    ) -> dict[str, Any]:
        if not self._responses:
            return {"kind": "Unknown", "fields": {}}
        return self._responses.pop(0)


def test_ephemeral_store_wipe_end_shift_and_retention_auto_purge(
    tmp_path: Path, monkeypatch: Any
) -> None:
    store_mod, _, _ = _load_hub_modules()
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path)

    # Default retention is 7 days (168 hours) when env override is absent (#85)
    monkeypatch.delenv("HUB_SESSION_RETENTION_HOURS", raising=False)
    assert store.load_hub_config().session_retention_hours == 168

    # Save persistent OfficerProfile in config/ (including legacy key tolerance)
    store.save_officer_profile(
        OfficerProfile.model_validate(
            {
                "agency": "Lansing PD",
                "rank": "Officer",
                "police_complaint_number": "LEGACY-IGNORED",
                "badge_number": "412",
            }
        )
    )

    # Create a 30-hour-old case and a fresh 1-hour-old case
    stale_time = datetime.now(UTC) - timedelta(hours=30)
    stale_case = InspectionCase(
        case_id="case-old",
        stage="stage_a",
        stage_a=StageAData(owner_name="Old Owner"),
    )
    store.upsert_case(stale_case)
    store.save_asset_bytes("cases/case-old/pages/p0.png", b"pngdata")
    store.cases["case-old"].updated_at = stale_time
    store.persist_session_state()

    fresh_case = InspectionCase(
        case_id="case-fresh",
        stage="stage_a",
        stage_a=StageAData(owner_name="Fresh Owner"),
    )
    store.upsert_case(fresh_case)
    store.save_asset_bytes("cases/case-fresh/pages/p0.png", b"pngdata")

    # Under 7-day (168h) retention, the 30h-old Stage A case survives for next-day TR-13B matching
    stats_7d = store.purge_stale_items()
    assert stats_7d["purged_cases"] == 0
    assert "case-old" in store.cases

    # Explicit 24h retention sweeper removes only stale case
    stats = store.purge_stale_items(max_age_hours=24)
    assert stats["purged_cases"] == 1
    assert "case-old" not in store.cases
    assert not (store.session_dir / "cases" / "case-old").exists()
    assert "case-fresh" in store.cases

    # End Shift & Purge All wipes everything in session/ while preserving OfficerProfile
    store.purge_all_session()
    assert store.cases == {}
    assert list(store.session_dir.iterdir()) == []
    assert store.load_officer_profile().badge_number == "412"


def test_wol_packet_and_waking_retry_plus_offline_fallback(tmp_path: Path) -> None:
    _, wol_mod, main_mod = _load_hub_modules()

    pkt = wol_mod.build_wol_magic_packet("AA:BB:CC:DD:EE:FF")
    assert len(pkt) == 102
    assert pkt[:6] == b"\xff" * 6

    wol_calls: list[tuple[str, str]] = []

    def fake_wol(mac: str, bcast: str) -> bytes:
        wol_calls.append((mac, bcast))
        return pkt

    # Worker fails first probe, wakes up on 2nd probe after WoL magic packet!
    waking_worker = FakeWorkerClient(
        responses=[
            {
                "kind": "TR-13B",
                "fields": {
                    "control_number": "540888",
                    "public_vin": "1HGCM82633A004352",
                    "public_vin_plate_missing_checked": False,
                    "records_inspection_date": "2026-12-10",
                },
            }
        ],
        online_after_calls=1,
    )
    app = main_mod.create_hub_app(
        data_dir=tmp_path / "wol_test",
        worker_client=waking_worker,
        wol_sender=fake_wol,
        wol_wait_seconds=1.0,
        wol_poll_interval=0.01,
        render_dpi=72,
    )
    client = TestClient(app)
    cfg = client.get("/api/config/hub").json()
    cfg["worker_mac_address"] = "AA:BB:CC:DD:EE:FF"
    client.put("/api/config/hub", json=cfg)

    pdf = _make_pdf_bytes("TR-13B", page_count=1)
    resp = client.post(
        "/api/cases/upload",
        files=[("files", ("tr13b_scan.pdf", pdf, "application/pdf"))],
    )
    assert resp.status_code == 200
    assert len(wol_calls) >= 1
    case = resp.json()
    assert case["stage"] == "stage_b"
    assert case["stage_b"]["control_number"] == "540888"
    assert case["crops"]["control_number"]["enhanced_crop_url"].endswith("_red.png")

    # Offline fallback when worker is permanently powered off
    offline_worker = FakeWorkerClient(responses=[], online_after_calls=999)
    app_off = main_mod.create_hub_app(
        data_dir=tmp_path / "offline_test",
        worker_client=offline_worker,
        wol_wait_seconds=0.02,
        wol_poll_interval=0.01,
        render_dpi=72,
    )
    client_off = TestClient(app_off)
    resp_off = client_off.post(
        "/api/cases/upload",
        files=[("files", ("TR-13A_scan.pdf", _make_pdf_bytes("TR-13A", 3), "application/pdf"))],
    )
    assert resp_off.status_code == 200
    off_case = resp_off.json()
    assert off_case["manual_fallback"] is True
    assert off_case["status"] == "manual_fallback"
    assert len(off_case["documents"][0]["page_image_urls"]) == 3
    assert "vin" in off_case["crops"]


def test_bulk_batch_grouping_receipt_assignment_and_websocket_sync(tmp_path: Path) -> None:
    _, _, main_mod = _load_hub_modules()
    worker = FakeWorkerClient(
        responses=[
            # TR-13A (1 page for fast test)
            {
                "kind": "TR-13A_P1",
                "fields": {
                    "owner_name": "Acme Auto LLC",
                    "ownership_type": "Business",
                    "vin": "1HGCM82633A004352",
                    "title_number": "MI-778899",
                    "title_state": "MI",
                    "title_state_inferred": True,
                    "has_dln": True,
                    "dln_state": "MI",
                    "applicant_dln": "S123456789012",
                    "tr13a_repairs_explanation": "Replaced hood",
                },
            },
            # Matching Vehicle Title PDF (same VIN -> merges onto Stage A case & confirms OH state!)
            {
                "kind": "Vehicle_Title",
                "fields": {
                    "vin": "1HGCM82633A004352",
                    "title_number": "OH-112233",
                    "title_state": "OH",
                    "title_state_inferred": False,
                    "bboxes": {
                        "title_state": [0.10, 0.05, 0.55, 0.14],
                    },
                },
            },
            # Multi-page Parts Receipt PDF (page 0 = Bumper, page 1 = Hood) -> routes to tray (#28)!
            {
                "kind": "Receipt",
                "fields": {
                    "seller": "LKQ Salvage",
                    "donor_vins": ["1FAFP40481F192837"],
                    "parts": [{"part_name": "Front Bumper", "seller": "LKQ Salvage"}],
                },
            },
            {
                "kind": "Receipt",
                "fields": {
                    "seller": "LKQ Salvage",
                    "donor_vins": ["1FAFP40481F192837"],
                    "parts": [{"part_name": "Hood Assembly", "seller": "LKQ Salvage"}],
                },
            },
        ]
    )

    app = main_mod.create_hub_app(
        data_dir=tmp_path / "sync_test",
        worker_client=worker,
        render_dpi=72,
    )
    client = TestClient(app)

    # Untrusted external web Origin MUST be rejected with 403!
    evil = client.get("/api/state", headers={"Origin": "https://evil-site.example"})
    assert evil.status_code == 403

    def _next_of_type(ws: Any, target: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        seen: list[dict[str, Any]] = []
        for _ in range(30):
            ev = ws.receive_json()
            seen.append(ev)
            if ev["type"] == target:
                return ev, seen
        raise AssertionError(f"Did not receive event {target!r}; saw {[e['type'] for e in seen]}")

    # Connect two concurrent WebSocket clients (simulating Desktop App + Browser Extension)
    with client.websocket_connect("/ws") as ws_desktop, client.websocket_connect("/ws") as ws_ext:
        snap1 = ws_desktop.receive_json()
        snap2 = ws_ext.receive_json()
        assert snap1["type"] == "state_snapshot"
        assert snap2["type"] == "state_snapshot"

        # Upload bulk batch of 3 separate PDFs
        resp = client.post(
            "/api/batch/upload",
            files=[
                ("files", ("tr13a.pdf", _make_pdf_bytes("A"), "application/pdf")),
                ("files", ("title.pdf", _make_pdf_bytes("T"), "application/pdf")),
                ("files", ("receipt.pdf", _make_pdf_bytes("R", page_count=2), "application/pdf")),
            ],
        )
        assert resp.status_code == 200
        batch = resp.json()
        assert len(batch["cases"]) == 1
        assert len(batch["unassigned_receipts"]) == 1
        case_id = batch["cases"][0]["case_id"]
        receipt_id = batch["unassigned_receipts"][0]["receipt_id"]
        # Vehicle Title merged cleanly onto the Stage A case and confirmed title_state="OH" (#25)
        assert batch["cases"][0]["stage_a"]["title_state"] == "OH"
        assert batch["cases"][0]["stage_a"]["title_state_inferred"] is False
        assert "title_state" in batch["cases"][0]["crops"]
        assert not any(f["field"] == "title_state" for f in batch["cases"][0]["flags"])

        # Both WS clients receive progress events (#19), gpu_status_changed, then queue_updated
        ev_d, seen_d = _next_of_type(ws_desktop, "queue_updated")
        ev_e, seen_e = _next_of_type(ws_ext, "queue_updated")
        assert any(e["type"] == "case_extraction_progress" for e in seen_d)
        assert any(e["type"] == "gpu_status_changed" for e in seen_d)
        assert any(e["type"] == "case_extraction_progress" for e in seen_e)
        assert case_id in ev_d["payload"]["reconciliations"]
        # Drain unassigned_receipts_updated
        _next_of_type(ws_desktop, "unassigned_receipts_updated")
        _next_of_type(ws_ext, "unassigned_receipts_updated")

        # Before receipt assignment, "Hood" from Part 2 explanation should be missing (#22)
        recon_before = client.get(f"/api/cases/{case_id}/receipt-reconciliation")
        assert recon_before.status_code == 200
        assert recon_before.json()["missing_count"] >= 1

        # Assign receipt to Stage A case and verify multi-page source_page_index preserved (#28)
        assign = client.post(
            f"/api/cases/{case_id}/assign-receipt", json={"receipt_id": receipt_id}
        )
        assert assign.status_code == 200
        assigned_parts = assign.json()["stage_a"]["receipt_parts"]
        assert len(assigned_parts) == 2
        assert assigned_parts[0]["source_page_index"] == 0
        assert assigned_parts[1]["source_page_index"] == 1
        _next_of_type(ws_desktop, "case_updated")
        _next_of_type(ws_ext, "case_updated")
        _next_of_type(ws_desktop, "unassigned_receipts_updated")
        _next_of_type(ws_ext, "unassigned_receipts_updated")

        # After receipt assignment, "Hood Assembly" on page 2 matches "Replaced hood" (#22, #28)
        recon_after = client.get(f"/api/cases/{case_id}/receipt-reconciliation")
        assert recon_after.status_code == 200
        recon_json = recon_after.json()
        assert recon_json["missing_count"] == 0
        assert recon_json["matched_count"] >= 1
        assert recon_json["rows"][0]["matched_receipt"]["source_page_index"] == 1

        # Hub config updates broadcast hub_config_updated to both clients
        hub_cfg = client.get("/api/config/hub").json()
        hub_cfg["session_retention_hours"] = 12
        cfg_resp = client.put("/api/config/hub", json=hub_cfg)
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["session_retention_hours"] == 12
        ev_cfg_d, _ = _next_of_type(ws_desktop, "hub_config_updated")
        ev_cfg_e, _ = _next_of_type(ws_ext, "hub_config_updated")
        assert ev_cfg_d["payload"]["hub_config"]["session_retention_hours"] == 12
        assert ev_cfg_e["payload"]["hub_config"]["session_retention_hours"] == 12

        # Inline edit phone quick-paste syncs to both clients
        patch = client.patch(
            f"/api/cases/{case_id}",
            json={"stage_a": {"owner_phone": "5175559988", "owner_phone_source": "manual"}},
        )
        assert patch.status_code == 200
        assert patch.json()["stage_a"]["owner_phone"] == "(517) 555-9988"
        _next_of_type(ws_desktop, "case_updated")
        _next_of_type(ws_ext, "case_updated")

        # End Shift Purge syncs session_purged to both clients
        purge = client.post("/api/session/purge")
        assert purge.status_code == 200
        _next_of_type(ws_desktop, "session_purged")
        _next_of_type(ws_ext, "session_purged")


def test_text_layer_kind_detection_and_vlm_jpeg_scaling() -> None:
    """Verify deterministic TR-13A/B text-layer kind_hint and 1600px JPEG encoding (#45)."""
    _load_hub_modules()
    ing_mod = importlib.import_module("local_hub_pkg.ingestion")

    big = Image.new("RGB", (2550, 3300), (255, 255, 255))
    vlm_bytes = ing_mod.encode_vlm_image_bytes(big, max_dim=1600, quality=88)
    assert vlm_bytes[:3] == b"\xff\xd8\xff"
    with Image.open(io.BytesIO(vlm_bytes)) as dec:
        assert max(dec.size) == 1600

    tr13a_blank = REPO_ROOT / "forms" / "templates" / "TR-13A_0826_blank.pdf"
    tr13b_blank = REPO_ROOT / "forms" / "templates" / "TR-13B_0417_blank.pdf"
    if tr13a_blank.exists() and tr13b_blank.exists():
        p_a = ing_mod.render_pdf_pages_with_text(tr13a_blank.read_bytes(), "tr13a.pdf", dpi=72)
        assert ing_mod.detect_kind_from_text_layer(p_a[0][1]) == "TR-13A_P1"
        assert ing_mod.detect_kind_from_text_layer(p_a[1][1]) == "TR-13A_P2"
        assert ing_mod.detect_kind_from_text_layer(p_a[2][1]) == "TR-13A_P3"

        p_b = ing_mod.render_pdf_pages_with_text(tr13b_blank.read_bytes(), "tr13b.pdf", dpi=72)
        assert ing_mod.detect_kind_from_text_layer(p_b[0][1]) == "TR-13B"


def test_non_blocking_multi_vehicle_extraction_queue(tmp_path: Path) -> None:
    """Verify back-to-back queuing, non-blocking cancel, and completion (#42, #43)."""
    _, _, main_mod = _load_hub_modules()

    release_first = asyncio.Event()
    calls: list[int] = []

    class GatedWorker:
        async def check_health(self) -> bool:
            return True

        async def extract_page(
            self, _img_bytes: bytes, kind_hint: DocumentKind | None = None
        ) -> dict[str, Any]:
            idx = len(calls)
            calls.append(idx)
            if idx == 0:
                await release_first.wait()
            return {
                "kind": "TR-13B",
                "fields": {
                    "control_number": f"54088{idx}",
                    "public_vin": "1HGCM82633A004352",
                    "public_vin_plate_missing_checked": False,
                },
            }

    app = main_mod.create_hub_app(
        data_dir=tmp_path / "queue_test",
        worker_client=GatedWorker(),
        render_dpi=72,
    )

    with TestClient(app) as client:
        # Enqueue Vehicle 1 -> returns 202 immediately while gated
        r1 = client.post(
            "/api/cases/enqueue",
            files=[("files", ("v1.pdf", _make_pdf_bytes("V1"), "application/pdf"))],
        )
        assert r1.status_code == 202
        job1_id = r1.json()["job"]["job_id"]

        # Wait briefly until Job 1 transitions to "extracting" on the background worker
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            q_now = client.get("/api/extraction-queue").json()["extraction_queue"]
            if q_now and q_now[0]["status"] == "extracting":
                break
            time.sleep(0.02)

        # Drop Vehicle 2 and Vehicle 3 while Vehicle 1 is still extracting!
        r2 = client.post(
            "/api/cases/enqueue",
            files=[("files", ("v2.pdf", _make_pdf_bytes("V2"), "application/pdf"))],
        )
        r3 = client.post(
            "/api/cases/enqueue",
            files=[("files", ("v3.pdf", _make_pdf_bytes("V3"), "application/pdf"))],
        )
        assert r2.status_code == 202
        assert r3.status_code == 202
        job2_id = r2.json()["job"]["job_id"]
        job3_id = r3.json()["job"]["job_id"]

        state = client.get("/api/state").json()
        assert len(state["extraction_queue"]) == 3
        assert state["extraction_queue"][0]["job_id"] == job1_id
        assert state["extraction_queue"][0]["status"] == "extracting"
        assert [j["status"] for j in state["extraction_queue"][1:]] == ["queued", "queued"]

        # Active job cannot be cancelled (409), pending Job 2 CAN be cancelled cleanly
        assert client.delete(f"/api/extraction-queue/{job1_id}").status_code == 409
        del_r2 = client.delete(f"/api/extraction-queue/{job2_id}")
        assert del_r2.status_code == 200
        assert [j["job_id"] for j in del_r2.json()["extraction_queue"]] == [job1_id, job3_id]

        # Let Job 1 finish -> Job 1 & Job 3 both complete; Vehicle 1 stays active
        release_first.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            st = client.get("/api/state").json()
            if len(st["cases"]) == 2 and st["extraction_queue"] == []:
                break
            time.sleep(0.03)

        final_state = client.get("/api/state").json()
        assert final_state["extraction_queue"] == []
        assert len(final_state["cases"]) == 2
        assert final_state["active_case_id"] == final_state["cases"][0]["case_id"]


def test_ingestion_coerces_malformed_worker_payloads_safely(tmp_path: Path) -> None:
    """Malformed worker dicts/nulls/string bools must not crash ingestion or wipe cases (#55)."""
    _, _, main_mod = _load_hub_modules()

    class QuirkyWorker:
        async def check_health(self) -> bool:
            return True

        async def extract_page(
            self, _img_bytes: bytes, kind_hint: DocumentKind | None = None
        ) -> dict[str, Any]:
            return {
                "kind": "TR-13B",
                "fields": {
                    "control_number": 540999,
                    "public_vin": "1HGCM82633A004352",
                    "public_vin_plate_missing_checked": "false",
                    "requires_parts_labeling": "yes",
                    "vehicle_passed": "false",
                    "records_inspection_duration_min": "15.0",
                    "physical_inspection_duration_min": True,
                    "inspection_address": {"street": "100 Main", "city": None, "state": None},
                    "parts_labeling_items": [
                        {"key": "part_hood", "label": None, "observed_number": 12345},
                        "bad-item",
                    ],
                },
            }

    app = main_mod.create_hub_app(
        data_dir=tmp_path / "quirky_hub",
        worker_client=QuirkyWorker(),
        render_dpi=72,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/cases/upload",
            files=[("files", ("tr13b.pdf", _make_pdf_bytes("B"), "application/pdf"))],
        )
        assert resp.status_code == 200
        sb = resp.json()["stage_b"]
        assert sb["control_number"] == "540999"
        assert sb["public_vin_plate_missing_checked"] is False
        assert sb["requires_parts_labeling"] is True
        assert sb["vehicle_passed"] is False
        assert sb["records_inspection_duration_min"] == 15
        assert sb["physical_inspection_duration_min"] is None
        assert sb["inspection_address"]["city"] == ""
        assert sb["inspection_address"]["state"] == "MI"
        assert len(sb["parts_labeling_items"]) == 14
        by_key = {p["key"]: p for p in sb["parts_labeling_items"]}
        assert by_key["hood"]["observed_number"] == "12345"


def test_patch_validation_error_returns_422_without_mutating_case(tmp_path: Path) -> None:
    """Invalid PATCH returns 422 without mutating case; Stage B flags short VIN (#56)."""
    _, _, main_mod = _load_hub_modules()

    class ShortVinWorker:
        async def check_health(self) -> bool:
            return True

        async def extract_page(
            self, _img_bytes: bytes, kind_hint: DocumentKind | None = None
        ) -> dict[str, Any]:
            return {
                "kind": "TR-13B",
                "fields": {
                    "control_number": "540123",
                    "public_vin": "SHORT123",
                    "public_vin_plate_missing_checked": False,
                },
            }

    app = main_mod.create_hub_app(
        data_dir=tmp_path / "patch_422",
        worker_client=ShortVinWorker(),
        render_dpi=72,
    )
    with TestClient(app) as client:
        up = client.post(
            "/api/cases/upload",
            files=[("files", ("tr13b.pdf", _make_pdf_bytes("B"), "application/pdf"))],
        )
        assert up.status_code == 200
        cid = up.json()["case_id"]
        # Invalid-length public VIN should emit a warning flag on Stage B
        assert any(
            f["field"] == "public_vin" and f["severity"] == "warning" for f in up.json()["flags"]
        )

        # Contradictory public VIN plate flags -> HTTP 422, display_label unchanged
        bad = client.patch(
            f"/api/cases/{cid}",
            json={
                "display_label": "SHOULD NOT STICK",
                "stage_b": {
                    "public_vin_plate_missing_checked": True,
                    "has_public_vin_plate": True,
                },
            },
        )
        assert bad.status_code == 422
        state = client.get("/api/state").json()
        assert state["cases"][0]["display_label"] != "SHOULD NOT STICK"

        # Canonical ISO date format in portal-payload + date_formats map for content.js (#57)
        ok_patch = client.patch(
            f"/api/cases/{cid}",
            json={"stage_b": {"records_inspection_date": "2026-12-10"}},
        )
        assert ok_patch.status_code == 200
        payload_resp = client.get(f"/api/cases/{cid}/portal-payload")
        assert payload_resp.status_code == 200
        pj = payload_resp.json()
        assert pj["pages"]["B2"]["records_inspection_date"] == "2026-12-10"
        assert "date_formats" in pj
        assert pj["date_formats"]["records_inspection_date"] == "DD-MM-YYYY"


def test_wol_multi_target_burst_wake_endpoint_and_http_pool_reset(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Verify multi-target WoL bursts, POST /api/worker/wake, and HTTP pool recycling (#82)."""
    store_mod, wol_mod, main_mod = _load_hub_modules()
    ing_mod = sys.modules["local_hub_pkg.ingestion"]

    assert wol_mod.is_configured_mac("A0:36:BC:AC:A8:3F") is True
    assert wol_mod.is_configured_mac("00:00:00:00:00:00") is False
    assert wol_mod.is_configured_mac("") is False
    assert wol_mod.is_configured_mac("not-a-mac") is False
    assert wol_mod.derive_subnet_broadcast("http://192.168.1.249:47822") == "192.168.1.255"
    assert wol_mod.derive_subnet_broadcast("http://127.0.0.1:47822") is None
    assert wol_mod.resolve_wol_targets("255.255.255.255", "http://192.168.1.249:47822") == [
        "255.255.255.255",
        "192.168.1.255",
    ]
    assert wol_mod.resolve_wol_targets("192.168.1.255", "http://192.168.1.249:47822") == [
        "192.168.1.255"
    ]

    sent_packets: list[tuple[int, str, int]] = []

    class FakeSocket:
        def __enter__(self) -> FakeSocket:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def setsockopt(self, *_args: Any) -> None:
            return None

        def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
            sent_packets.append((len(data), addr[0], addr[1]))
            return len(data)

    with monkeypatch.context() as mp:
        mp.setattr(wol_mod.socket, "socket", lambda *_args, **_kw: FakeSocket())
        pkt = wol_mod.send_wol_packet(
            "A0:36:BC:AC:A8:3F",
            "255.255.255.255",
            worker_url="http://192.168.1.249:47822",
            repeat=2,
        )
    assert len(pkt) == 102
    assert len(sent_packets) == 2 * 2 * 2  # repeat=2 x 2 targets x 2 ports (9, 7)
    assert {addr for _, addr, _ in sent_packets} == {"255.255.255.255", "192.168.1.255"}
    assert {port for _, _, port in sent_packets} == {9, 7}

    # POST /api/worker/wake reports missing MAC, invalid MAC, and successful wake
    wol_calls: list[tuple[str, str, str]] = []

    def fake_wol(mac: str, bcast: str, *, worker_url: str = "") -> bytes:
        wol_calls.append((mac, bcast, worker_url))
        return pkt

    # 1: r_no_mac, 2: put probe, 3: r_bad_mac, 4: r_ok pre-WoL, 5: r_ok post-WoL -> True
    worker = FakeWorkerClient(responses=[], online_after_calls=4)
    app = main_mod.create_hub_app(
        data_dir=tmp_path / "wake_api",
        worker_client=worker,
        wol_sender=fake_wol,
        wol_wait_seconds=1.0,
        wol_poll_interval=0.01,
    )
    with TestClient(app) as client:
        # Missing MAC
        r_no_mac = client.post("/api/worker/wake")
        assert r_no_mac.status_code == 200
        assert r_no_mac.json()["ok"] is False
        assert "MAC address" in r_no_mac.json()["message"]

        # Invalid MAC
        cfg = client.get("/api/config/hub").json()
        cfg["worker_mac_address"] = "00:00:00:00:00:00"
        cfg["worker_url"] = "http://192.168.1.249:47822"
        client.put("/api/config/hub", json=cfg)
        r_bad_mac = client.post("/api/worker/wake")
        assert r_bad_mac.json()["ok"] is False
        assert "Invalid" in r_bad_mac.json()["message"]

        # Valid MAC -> sends WoL and wakes up cleanly
        cfg["worker_mac_address"] = "A0:36:BC:AC:A8:3F"
        client.put("/api/config/hub", json=cfg)
        r_ok = client.post("/api/worker/wake")
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        assert r_ok.json()["sent_wol"] is True
        assert r_ok.json()["gpu_status"] == "ready"
        assert wol_calls == [
            ("A0:36:BC:AC:A8:3F", cfg["worker_broadcast_ip"], "http://192.168.1.249:47822")
        ]

    # HttpWorkerClient recycles pooled AsyncClient after 2 consecutive probe failures
    store = store_mod.EphemeralSessionStore(data_dir=tmp_path / "pool_reset")
    http_worker = ing_mod.HttpWorkerClient(store)
    created_clients: list[Any] = []

    class FakeAsyncClient:
        def __init__(self) -> None:
            self.is_closed = False
            created_clients.append(self)

        async def get(self, *_args: Any, **_kw: Any) -> Any:
            import httpx

            raise httpx.ConnectError("simulated wifi drop")

        async def aclose(self) -> None:
            self.is_closed = True

    monkeypatch.setattr(http_worker, "_get_client", lambda: created_clients[-1])
    created_clients.append(FakeAsyncClient())
    http_worker._client = created_clients[0]

    assert asyncio.run(http_worker.check_health()) is False
    assert created_clients[0].is_closed is False
    assert asyncio.run(http_worker.check_health()) is False
    assert created_clients[0].is_closed is True
