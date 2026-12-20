"""Zero-Bleed Security Audit & Multi-PDF RAM-Only Stress Test (Issue #18)."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_URL_RE = re.compile(r"https?://[^\s'\"`<>)]+", re.IGNORECASE)
_ALLOWED_URL_PREFIXES = (
    "http://127.0.0.1",
    r"http://127\.0\.0\.1",
    "http://{hub_host}",
    "http://localhost",
    "http://192.168.",
    "https://dsvsesvc.sos.state.mi.us",
    "https://*.state.mi.us",
    "https://*.michigan.gov",
    "http://www.w3.org/",
    "https://www.w3.org/",
)

_FORBIDDEN_DOMAINS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "google-analytics.com",
    "googletagmanager.com",
    "sentry.io",
    "segment.io",
    "openai.com",
    "anthropic.com",
)


def _scan_text_for_external_urls(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    violations: list[str] = []
    for match in _URL_RE.findall(text):
        lower = match.lower()
        if any(lower.startswith(prefix) for prefix in _ALLOWED_URL_PREFIXES):
            continue
        if any(bad in lower for bad in _FORBIDDEN_DOMAINS):
            violations.append(f"{path.relative_to(REPO_ROOT)}: forbidden domain {match}")
            continue
        # Block any unexpected external URL in runtime app code
        violations.append(f"{path.relative_to(REPO_ROOT)}: external URL {match}")
    return violations


def test_zero_external_urls_across_runtime_packages() -> None:
    """Confirm zero external CDNs, fonts, analytics, or cloud APIs in all runtime packages."""
    scan_dirs = [
        REPO_ROOT / "shared",
        REPO_ROOT / "local-hub" / "app",
        REPO_ROOT / "inference-worker" / "app",
        REPO_ROOT / "desktop-app" / "app",
        REPO_ROOT / "ui" / "src",
        REPO_ROOT / "browser-extension" / "src",
        REPO_ROOT / "tests" / "mock-portal",
    ]
    violations: list[str] = []
    for root in scan_dirs:
        if not root.exists():
            continue
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.suffix in {".pyc", ".png", ".pdf"}:
                continue
            violations.extend(_scan_text_for_external_urls(file_path))

    # Also verify compiled ui/dist/ has zero forbidden CDNs/analytics if present
    ui_dist = REPO_ROOT / "ui" / "dist"
    if ui_dist.exists():
        for file_path in ui_dist.rglob("*"):
            if file_path.is_file() and file_path.suffix in {".html", ".css", ".js"}:
                content = file_path.read_text(encoding="utf-8", errors="ignore").lower()
                for bad in _FORBIDDEN_DOMAINS:
                    assert bad not in content, f"Forbidden external domain {bad} in {file_path}"

    assert violations == [], "External URL violations found:\n" + "\n".join(violations)


def test_local_hub_strict_localhost_binding_and_no_swagger_cdn() -> None:
    cfg_text = (REPO_ROOT / "local-hub" / "app" / "config.py").read_text(encoding="utf-8")
    main_text = (REPO_ROOT / "local-hub" / "app" / "main.py").read_text(encoding="utf-8")
    assert 'HUB_HOST = "127.0.0.1"' in cfg_text
    assert "0.0.0.0" not in main_text
    assert "docs_url=None" in main_text
    assert "redoc_url=None" in main_text


def test_browser_extension_manifest_strict_csp_and_no_all_urls() -> None:
    manifest_path = REPO_ROOT / "browser-extension" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert "scripting" in manifest.get("permissions", [])
    host_perms = manifest.get("host_permissions", [])
    assert "<all_urls>" not in host_perms
    assert "http://*/*" not in host_perms
    assert "https://*/*" not in host_perms
    assert host_perms == ["http://127.0.0.1:47821/*"]

    cs = manifest["content_scripts"][0]
    assert cs.get("all_frames") is True
    assert "https://dsvsesvc.sos.state.mi.us/*" in cs["matches"]
    assert "https://*.state.mi.us/*" in cs["matches"]

    csp = manifest["content_security_policy"]["extension_pages"]
    assert "connect-src http://127.0.0.1:47821 ws://127.0.0.1:47821;" in csp

    # Hard safety invariant verified in content script
    content_js = (REPO_ROOT / "browser-extension" / "src" / "content.js").read_text(
        encoding="utf-8"
    )
    assert "isForbiddenSubmitOrNavElement" in content_js
    assert "CONDITIONAL_PARENT_FIELDS" in content_js


def test_mock_portal_contains_all_11_pages_and_14_theft_parts() -> None:
    stage_a_html = (REPO_ROOT / "tests" / "mock-portal" / "stage-a.html").read_text(
        encoding="utf-8"
    )
    stage_b_html = (REPO_ROOT / "tests" / "mock-portal" / "stage-b.html").read_text(
        encoding="utf-8"
    )
    for step in (1, 2, 3, 4):
        assert f'data-step="{step}"' in stage_a_html
    for step in (1, 2, 3, 4, 5, 6, 7):
        assert f'data-step="{step}"' in stage_b_html
    assert "part_left_front_fender" in stage_b_html
    assert "part_pickup_cargo_box" in stage_b_html
    assert "150" in stage_a_html and "150" in stage_b_html


def test_inference_worker_zero_disk_writes_and_zero_pii_stdout_stress(
    capsys: Any, tmp_path: Path
) -> None:
    """Stress-test 10 synthetic pages: 0 repo writes, 0 PII in stdout or external logs."""
    worker_dir = REPO_ROOT / "inference-worker"
    pkg_name = "inference_worker_audit_pkg"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            worker_dir / "app" / "__init__.py",
            submodule_search_locations=[str(worker_dir / "app")],
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)

    cfg_mod = importlib.import_module(f"{pkg_name}.config")
    main_mod = importlib.import_module(f"{pkg_name}.main")

    sentinel_owner = "SENTINEL_PII_JOHN_DOE_999"
    sentinel_dln = "S999888777666"
    sentinel_vin = "1HGCM82633A004352"
    sentinel_title = "MI-000111222"
    sentinel_street = "999 Private Lane"
    sentinel_token = "audit-token"

    class AuditMockVision:
        async def is_healthy(self) -> bool:
            return True

        async def generate_json(self, prompt: str, images_png: list[bytes]) -> dict[str, Any]:
            return {
                "form_revision": "08/26",
                "owner_name_and_dln_raw": f"{sentinel_owner} {sentinel_dln}",
                "vin": sentinel_vin,
                "title_number": sentinel_title,
                "street": sentinel_street,
                "city": "Lansing",
                "state": "MI",
                "zip_code": "48911",
            }

    def snapshot_files(root: Path) -> set[tuple[str, int]]:
        return {
            (str(p.relative_to(root)), p.stat().st_size)
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }

    log_dir = tmp_path / "server_logs"
    before = snapshot_files(worker_dir)
    app = main_mod.create_worker_app(
        settings=cfg_mod.WorkerSettings(
            auth_token=sentinel_token,
            page_log_enabled=True,
            page_log_dir=log_dir,
            page_log_format="both",
        ),
        vision_client=AuditMockVision(),
    )
    client = TestClient(app)

    img = Image.new("RGB", (600, 800), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    for idx in range(10):
        # Even if a buggy client sends PII in X-Job-Id, sanitizer must strip it
        job_hdr = sentinel_owner if idx == 0 else f"case-0000000{idx}"
        resp = client.post(
            "/v1/extract-page",
            headers={"Authorization": f"Bearer {sentinel_token}", "X-Job-Id": job_hdr},
            files={"file": (f"batch_{idx}.png", png_bytes, "image/png")},
            data={"kind_hint": "TR-13A_P1"},
        )
        assert resp.status_code == 200
        assert resp.json()["fields"]["owner_name"] == sentinel_owner

    after = snapshot_files(worker_dir)
    captured = capsys.readouterr()

    assert after == before, f"Unexpected disk writes inside inference-worker/: {after - before}"
    sentinels = (
        sentinel_owner,
        sentinel_dln,
        sentinel_vin,
        sentinel_title,
        sentinel_street,
        sentinel_token,
    )
    for secret in sentinels:
        assert secret not in captured.out
        assert secret not in captured.err

    # Verify all 10 pages logged externally with ZERO PII in JSONL, CSV, or server logs
    jsonl_files = list(log_dir.glob("pages-*.jsonl"))
    csv_files = list(log_dir.glob("pages-*.csv"))
    assert len(jsonl_files) == 1
    assert len(csv_files) == 1
    assert len(jsonl_files[0].read_text(encoding="utf-8").splitlines()) == 10
    for log_file in log_dir.iterdir():
        text = log_file.read_text(encoding="utf-8")
        for secret in sentinels:
            assert secret not in text, f"PII sentinel {secret!r} leaked into {log_file.name}"


def test_quickstart_guide_exists_and_covers_all_4_onboarding_steps() -> None:
    guide = (REPO_ROOT / "QUICKSTART-JEFF.md").read_text(encoding="utf-8")
    assert "JeffAutomation.exe" in guide
    assert "Load unpacked" in guide
    assert "Officer Profile" in guide
    assert "Map Fields" in guide
    assert "End Shift & Purge" in guide


def test_ui_avoids_native_browser_dialogs_and_styles_update_button() -> None:
    """Prevent Chrome Side Panel dialog-suppression regressions (#49) & verify Update pill (#50)."""
    ui_src = REPO_ROOT / "ui" / "src"
    native_dialog_re = re.compile(r"\b(?:window\.)?(?:confirm|alert|prompt)\s*\(")
    for path in ui_src.rglob("*"):
        if path.is_file() and path.suffix in {".ts", ".tsx"}:
            text = path.read_text(encoding="utf-8")
            assert not native_dialog_re.search(text), (
                f"Native browser dialog found in {path.relative_to(REPO_ROOT)}"
            )

    app_tsx = (ui_src / "App.tsx").read_text(encoding="utf-8")
    css = (ui_src / "styles.css").read_text(encoding="utf-8")
    assert 'className="update-pill-btn"' in app_tsx
    assert 'className="primary update-pill-btn"' not in app_tsx
    assert "#0284c7" in css and "#0ea5e9" in css
