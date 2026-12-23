"""Offline mocked unit tests for the stateless LAN 4080 inference worker (Issue #6)."""

from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKER_DIR = REPO_ROOT / "inference-worker"


def _load_worker_modules() -> tuple[Any, Any]:
    """Import inference-worker/app cleanly without clashing with local-hub/app."""
    pkg_name = "inference_worker_pkg"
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

    cfg_mod = importlib.import_module(f"{pkg_name}.config")
    main_mod = importlib.import_module(f"{pkg_name}.main")
    return cfg_mod, main_mod


class MockVisionClient:
    """Deterministic fake Ollama vision client for 100% offline worker tests."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, int]] = []
        self.call_models: list[str | None] = []

    async def is_healthy(self) -> bool:
        return True

    async def generate_json(
        self,
        prompt: str,
        images_png: list[bytes],
        *,
        model: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((prompt[:40], len(images_png)))
        self.call_models.append(model)
        if not self._responses:
            return {}
        return self._responses.pop(0)


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (800, 1000), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_worker_auth_enforced_and_health_open() -> None:
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(
        auth_token="super-secret-lan-token", ollama_keep_alive="3m", page_log_enabled=False
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=MockVisionClient([]))
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["keep_alive"] == "3m"

    # Missing & wrong bearer tokens rejected with 401
    png = _sample_png_bytes()
    assert (
        client.post("/v1/classify", files={"file": ("p.png", png, "image/png")}).status_code == 401
    )
    assert (
        client.post(
            "/v1/classify",
            headers={"Authorization": "Bearer wrong-token"},
            files={"file": ("p.png", png, "image/png")},
        ).status_code
        == 401
    )


def test_tr13a_p1_combined_owner_dln_and_pass2_vin_reread() -> None:
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    mock = MockVisionClient(
        [
            # Pass 1 TR-13A P1 with corrupted VIN ('B' instead of '8') & business + MI DLN
            {
                "form_revision": "08/26",
                "owner_name_and_dln_raw": "ACME AUTO SALES LLC  M456789012345",
                "owner_phone": "",
                "owner_phone_source": "missing",
                "title_number": "MI-55443322",
                "title_state": "",
                "street": "123 Main St Suite 4",
                "city": "Lansing",
                "state": "MI",
                "zip_code": "48911",
                "vin": "1HGCMB2633A004352",
                "year": "2003",
                "make": "Honda",
                "model": "Accord",
                "repairs_explanation": "Replaced hood and front bumper",
            },
            # Pass 2 zoomed VIN crop fixes B -> 8!
            {"value": "1HGCM82633A004352"},
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("tr13a_p1.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13A_P1"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "TR-13A_P1"
    assert "vin" in body["pass2_rereads"]
    fields = body["fields"]
    assert fields["owner_name"] == "ACME AUTO SALES LLC"
    assert fields["ownership_type"] == "Business"
    assert fields["has_dln"] is True
    assert fields["dln_state"] == "MI"
    assert fields["applicant_dln"] == "M456789012345"
    assert fields["vin"] == "1HGCM82633A004352"
    assert fields["title_state"] == "MI"
    # Title number "MI-55443322" explicitly carries the MI state prefix (#25)
    assert fields["title_state_inferred"] is False


def test_tr13b_red_control_pass2_and_inverted_public_vin_checkbox() -> None:
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    mock = MockVisionClient(
        [
            # Pass 1: control_number blank -> triggers Pass 2 red-boosted crop!
            # Paper missing checkbox is True -> has_public_vin_plate MUST become False!
            {
                "control_number": "",
                "applicant_full_name": "John Allen Doe",
                "dln_raw": "D-111-222-333-444",
                "public_vin_plate_missing_checked": True,
                "missing_vin_plate_reason": "Damaged dash replaced",
                "public_vin": "1HGCM82633A004352",
                "federal_cert_label_vin": "1HGCM82633A004352",
                "records_inspection_date": "12/10/26",
                "records_inspection_duration_min": "15",
                "physical_inspection_date": "12/11/26",
                "physical_inspection_duration_min": "30",
                "lein_ncic_check_date": "12/10/26",
                "inspection_fee": "100",
                "inspection_street": "900 S Cedar St",
                "inspection_city_zip": "Lansing 48910",
                "requires_parts_labeling": True,
                "parts_labeling": {"left_front_fender": "1HGCM82633A004352", "hood": "DOT-R-1"},
                "comments": "Passed inspection.",
                "vehicle_passed": True,
            },
            # Pass 2 red-boosted control number re-read sends single enhanced image (ollama#17321)
            {"value": "540888"},
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("tr13b.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13B"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "control_number" in body["pass2_rereads"]
    assert mock.calls[1][1] == 1  # Single-image call fixes ollama#17321 frame-merge bug
    assert mock.call_models[0] == "qwen3.5:9b"
    assert mock.call_models[1] == "qwen3.5:9b"
    fields = body["fields"]
    assert fields["control_number"] == "540888"
    assert fields["has_public_vin_plate"] is False
    assert fields["public_vin_plate_missing_checked"] is True
    assert fields["applicant_first_name"] == "John"
    assert fields["applicant_middle_name"] == "Allen"
    assert fields["applicant_last_name"] == "Doe"
    assert fields["dln_state"] == "MI"
    assert fields["dln_number"] == "D111222333444"
    assert fields["records_inspection_date"] == "2026-12-10"
    assert fields["inspection_address"]["state"] == "MI"
    assert fields["requires_parts_labeling"] is True
    assert fields["vehicle_passed"] is True


def test_vehicle_title_prefers_issuing_header_nj_over_conflicting_fl() -> None:
    """Verify NJ title with FL address resolves to NJ & captures Sharpie complaint (#38, #39)."""
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    mock = MockVisionClient(
        [
            # Pass 1: header says NEW JERSEY, but title_state mistakenly returned FL from address
            {
                "issuing_authority_header": "STATE OF NEW JERSEY MOTOR VEHICLE COMMISSION",
                "vin": "1HGCM82633A004352",
                "title_number": "NJ123456789",
                "title_state": "FL",
                "owner_name": "Jane Doe",
                "police_complaint_number": "26-00419",
                "bboxes": {"title_state": [0.1, 0.03, 0.9, 0.14]},
            },
            # Pass 2 top-banner zoom re-read confirms New Jersey -> NJ
            {
                "issuing_authority_header": "STATE OF NEW JERSEY",
                "title_state": "NJ",
            },
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("nj_title.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "Vehicle_Title"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "title_state" in body["pass2_rereads"]
    assert body["fields"]["title_state"] == "NJ"
    assert body["fields"]["title_state_inferred"] is False
    assert body["fields"]["police_complaint_number"] == "26-00419"


def test_worker_defaults_qwen3vl_4b_instruct_and_handles_nondict_parts_and_jpeg() -> None:
    """Verify qwen3-vl:4b-instruct defaults, parts_labeling guard, and JPEG upload (#45)."""
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    assert cfg_mod.WorkerSettings(auth_token="x").ollama_vision_model == "qwen3-vl:4b-instruct"
    assert cfg_mod.WorkerSettings(auth_token="x").ollama_keep_alive == "10m"

    mock = MockVisionClient(
        [
            {
                "control_number": "540888",
                "public_vin": "1HGCM82633A004352",
                "dln_raw": "M123456789012",
                "records_inspection_date": "12/10/26",
                "physical_inspection_date": "12/10/26",
                "lein_ncic_check_date": "12/10/26",
                "vehicle_passed": True,
                "requires_parts_labeling": False,
                "parts_labeling": "",
            }
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    buf = io.BytesIO()
    Image.new("RGB", (800, 1000), (255, 255, 255)).save(buf, format="JPEG", quality=85)
    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("page.jpg", buf.getvalue(), "image/jpeg")},
        data={"kind_hint": "TR-13B"},
    )
    assert resp.status_code == 200
    assert resp.json()["fields"]["parts_labeling_items"] == []


def test_adversarial_vlm_coercion_and_json_parser() -> None:
    """Verify string booleans, null cells, 15.0 floats, part_* keys & <think> JSON (#55)."""
    cfg_mod, main_mod = _load_worker_modules()
    ollama_mod = importlib.import_module("inference_worker_pkg.ollama_client")

    # <think> block with JSON-like braces must not fool raw_decode
    parsed, failed = ollama_mod.parse_model_json_with_status(
        '<think>{"draft": true}</think>\nHere is the result: {"kind": "TR-13B"} (note: {ok})'
    )
    assert failed is False
    assert parsed == {"kind": "TR-13B"}

    # TR-13B with string "false", "no", 15.0, "10.0 min", part_hood key, null text
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    mock = MockVisionClient(
        [
            {
                "control_number": "540888",
                "public_vin": "1HGCM82633A004352",
                "dln_raw": "M123456789012",
                "records_inspection_date": "12/10/26",
                "physical_inspection_date": "12/10/26",
                "lein_ncic_check_date": "12/10/26",
                "public_vin_plate_missing_checked": "false",
                "requires_parts_labeling": "yes",
                "parts_labeling": {"part_hood": "MI-991", "Left Front Fender": None},
                "vehicle_passed": "no",
                "records_inspection_duration_min": 15.0,
                "physical_inspection_duration_min": "10.0 min",
                "comments": None,
            },
            # TR-13A P1 with "Michigan" title_state, null owner_phone, "false" failed_prev
            {
                "owner_name": "Jane Doe",
                "dln_raw": "D123456789012",
                "owner_phone": None,
                "title_state": "Michigan",
                "vin": "1HGCM82633A004352",
                "failed_previous_inspection": "false",
            },
            # TR-13A P2 with non-dict entry and null cells
            {
                "major_parts": [
                    "bad-row",
                    {"part_name": "Hood", "year": 2020, "make": None, "vin_or_id": None},
                ]
            },
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    r_b = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("b.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13B"},
    )
    assert r_b.status_code == 200
    fb = r_b.json()["fields"]
    assert fb["public_vin_plate_missing_checked"] is False
    assert fb["has_public_vin_plate"] is True
    assert fb["requires_parts_labeling"] is True
    assert fb["vehicle_passed"] is False
    assert fb["records_inspection_duration_min"] == 15
    assert fb["physical_inspection_duration_min"] == 10
    assert fb["comments"] == ""
    by_key = {p["key"]: p for p in fb["parts_labeling_items"]}
    assert by_key["hood"]["observed_number"] == "MI-991"
    assert by_key["left_front_fender"]["observed_number"] == ""

    r_a1 = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("a1.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13A_P1"},
    )
    assert r_a1.status_code == 200
    fa1 = r_a1.json()["fields"]
    assert fa1["title_state"] == "MI"
    assert fa1["owner_phone"] == ""
    assert fa1["failed_previous_inspection"] is False
    assert fa1["has_dln"] is True
    assert fa1["applicant_dln"] == "D123456789012"

    r_a2 = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("a2.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13A_P2"},
    )
    assert r_a2.status_code == 200
    mp = r_a2.json()["fields"]["major_parts"]
    assert len(mp) == 1
    assert mp[0]["part_name"] == "Hood"
    assert mp[0]["year"] == "2020"
    assert mp[0]["make"] == ""


def test_ollama_client_guards_null_message_payload() -> None:
    """Ensure {"message": null} never crashes OllamaVisionClient.generate_json (#55)."""
    import asyncio

    import httpx

    cfg_mod, _ = _load_worker_modules()
    ollama_mod = importlib.import_module("inference_worker_pkg.ollama_client")

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": None})

    client_obj = ollama_mod.OllamaVisionClient(cfg_mod.WorkerSettings(auth_token="t"))
    client_obj._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def _run() -> dict[str, Any]:
        try:
            return await client_obj.generate_json("test", [b"png"])
        finally:
            await client_obj.aclose()

    assert asyncio.run(_run()) == {}


def test_receipt_extractor_captures_vehicle_vin_and_donor_vins() -> None:
    """Verify RECEIPT_PROMPT postprocessor normalizes vehicle_vin alongside donor_vins (#86)."""
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="test-token", page_log_enabled=False)
    mock = MockVisionClient(
        [
            {
                "seller": "Lansing Collision",
                "owner_phone": "517-555-0199",
                "vehicle_vin": "1hgcm82633a004352",
                "donor_vins": ["1fafp40481f192837"],
                "parts": [
                    {
                        "part_name": "Front Bumper",
                        "seller": "",
                        "invoice_or_donor_vin": "1FAFP40481F192837",
                    }
                ],
            }
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer test-token"},
        files={"file": ("receipt.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "Receipt"},
    )
    assert resp.status_code == 200
    fields = resp.json()["fields"]
    assert fields["vehicle_vin"] == "1HGCM82633A004352"
    assert fields["donor_vins"] == ["1FAFP40481F192837"]
    assert fields["parts"][0]["seller"] == "Lansing Collision"


def test_class_r1_routing_config_and_ollama_client_hardening(monkeypatch: Any) -> None:
    """Verify OLLAMA_TR13B_MODEL routing, think=False, num_predict=2048 & ollama#17321 (#91)."""
    import asyncio
    import json

    import httpx
    import pytest

    cfg_mod, main_mod = _load_worker_modules()
    ollama_mod = importlib.import_module("inference_worker_pkg.ollama_client")

    # 1. Config env parsing (default, explicit, and "same" fallback)
    monkeypatch.delenv("OLLAMA_TR13B_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_PREDICT", raising=False)
    c_def = cfg_mod.WorkerSettings.from_env()
    assert c_def.ollama_vision_model == "qwen3-vl:4b-instruct"
    assert c_def.ollama_tr13b_model == "qwen3.5:9b"
    assert c_def.ollama_num_predict == 2048

    monkeypatch.setenv("OLLAMA_VISION_MODEL", "custom-fast:4b")
    monkeypatch.setenv("OLLAMA_TR13B_MODEL", "same")
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "3072")
    c_same = cfg_mod.WorkerSettings.from_env()
    assert c_same.ollama_tr13b_model == "custom-fast:4b"
    assert c_same.ollama_num_predict == 3072

    # 2. Ollama payload enforces think=False, num_predict=2048, and per-call model override
    captured: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(200, json={"message": {"content": '{"ok": true}'}})

    settings = cfg_mod.WorkerSettings(
        auth_token="t",
        ollama_vision_model="qwen3-vl:4b-instruct",
        ollama_tr13b_model="qwen3.5:9b",
    )
    client_obj = ollama_mod.OllamaVisionClient(settings)
    client_obj._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def _call() -> None:
        try:
            await client_obj.generate_json("fast", [_sample_png_bytes()])
            await client_obj.generate_json("13b", [_sample_png_bytes()], model="qwen3.5:9b")
            with pytest.raises(ValueError, match="ollama#17321"):
                await client_obj.generate_json(
                    "bad-multi", [_sample_png_bytes(), _sample_png_bytes()]
                )
        finally:
            await client_obj.aclose()

    asyncio.run(_call())
    assert len(captured) == 2
    assert captured[0]["model"] == "qwen3-vl:4b-instruct"
    assert captured[0]["think"] is False
    assert captured[0]["options"]["num_predict"] == 2048
    assert captured[1]["model"] == "qwen3.5:9b"
    assert captured[1]["think"] is False
    assert captured[1]["options"]["num_predict"] == 2048

    # 3. /health exposes tr13b_model and non-13B routes stay on default model (None override)
    mock = MockVisionClient([{"seller": "Ace", "parts": []}])
    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(auth_token="tok", page_log_enabled=False),
        vision_client=mock,
    )
    client = TestClient(app)
    h = client.get("/health").json()
    assert h["model"] == "qwen3-vl:4b-instruct"
    assert h["tr13b_model"] == "qwen3.5:9b"

    r_rec = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer tok"},
        files={"file": ("r.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "Receipt"},
    )
    assert r_rec.status_code == 200
    assert mock.call_models == [None]


def test_tr13b_pass2_expansion_sequential_ctrl_and_unconditional_parts() -> None:
    """Verify #92 location split/unconditional parts & #93 expanded single-image Pass-2."""
    cfg_mod, main_mod = _load_worker_modules()
    settings = cfg_mod.WorkerSettings(auth_token="tok", page_log_enabled=False)

    mock = MockVisionClient(
        [
            # Pass 1: bad ctrl, empty public_vin (plate not missing), empty dates, bad DLN,
            # null vehicle_passed, concatenated address, requires_parts_labeling=False BUT
            # handwritten parts_labeling line present (Blind Holdout bug fix!)
            {
                "control_number": "ABC",
                "public_vin": "",
                "public_vin_plate_missing_checked": False,
                "dln_raw": "?",
                "records_inspection_date": "",
                "physical_inspection_date": "",
                "lein_ncic_check_date": "",
                "vehicle_passed": None,
                "inspection_street": "1234 FORD RD DEARBORN MI 48126",
                "inspection_city_zip": "",
                "requires_parts_labeling": False,
                "parts_labeling": {"hood": "DOT-R-999"},
            },
            # Control # enhanced returns non-digits -> triggers sequential fallback to raw crop!
            {"value": "??"},
            {"value": "541234"},
            # Empty public_vin Pass-2
            {"value": "1HGCM82633A004352"},
            # Empty dates Pass-2 (records, physical, lein)
            {"value": "12/15/26"},
            {"value": "12/16/26"},
            {"value": "12/15/26"},
            # Invalid DLN Pass-2
            {"value": "M 123 456 789 012"},
            # Null vehicle_passed Pass-2
            {"vehicle_passed": True},
        ]
    )
    app = main_mod.create_worker_app(settings=settings, vision_client=mock)
    client = TestClient(app)

    resp = client.post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer tok"},
        files={"file": ("b.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13B"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert set(body["pass2_rereads"]) == {
        "control_number",
        "public_vin",
        "records_inspection_date",
        "physical_inspection_date",
        "lein_ncic_check_date",
        "dln_number",
        "vehicle_passed",
    }
    # Every single call used qwen3.5:9b and sent strictly 1 image (ollama#17321 safe!)
    assert all(m == "qwen3.5:9b" for m in mock.call_models)
    assert all(img_cnt == 1 for _, img_cnt in mock.calls)

    f = body["fields"]
    assert f["control_number"] == "541234"
    assert f["public_vin"] == "1HGCM82633A004352"
    assert f["records_inspection_date"] == "2026-12-15"
    assert f["physical_inspection_date"] == "2026-12-16"
    assert f["lein_ncic_check_date"] == "2026-12-15"
    assert f["dln_number"] == "M123456789012"
    assert f["vehicle_passed"] is True
    assert f["inspection_address"]["street"] == "1234 FORD RD"
    assert f["inspection_address"]["city"] == "DEARBORN"
    assert f["inspection_address"]["zip_code"] == "48126"
    assert f["requires_parts_labeling"] is False
    assert f["parts_labeling_items"] == [
        {"key": "hood", "label": "Hood", "observed_number": "DOT-R-999"}
    ]

    # Missing-plate & UTL sentinel must NOT trigger public_vin Pass-2
    mock_utl = MockVisionClient(
        [
            {
                "control_number": "540888",
                "public_vin": "UTL",
                "public_vin_plate_missing_checked": True,
                "dln_raw": "M123456789012",
                "records_inspection_date": "12/10/26",
                "physical_inspection_date": "12/10/26",
                "lein_ncic_check_date": "12/10/26",
                "vehicle_passed": False,
            }
        ]
    )
    app_utl = main_mod.create_worker_app(settings=settings, vision_client=mock_utl)
    r_utl = TestClient(app_utl).post(
        "/v1/extract-page",
        headers={"Authorization": "Bearer tok"},
        files={"file": ("utl.png", _sample_png_bytes(), "image/png")},
        data={"kind_hint": "TR-13B"},
    )
    assert r_utl.status_code == 200
    assert r_utl.json()["pass2_rereads"] == []
    assert len(mock_utl.calls) == 1
    assert r_utl.json()["fields"]["public_vin"] == "UTL"
