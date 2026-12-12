"""Synthetic zero-PII benchmark for the 4080 inference worker (Issue #6).

Generates a synthetic in-memory TR-13B PNG (fake VIN, fake control number), posts it to the
local worker, times the round-trip, and verifies zero bytes are written inside inference-worker/.
"""

from __future__ import annotations

import io
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")


def build_synthetic_tr13b_png() -> bytes:
    """Create a synthetic high-contrast TR-13B test page strictly in memory (zero real PII)."""
    img = Image.new("RGB", (1700, 2200), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((100, 110), "MICHIGAN DEPARTMENT OF STATE - SALVAGE RECERTIFICATION", fill=(0, 0, 0))
    # Top-right red Control Number in exact normalized region (x: 0.80..0.955, y: 0.042..0.092)
    draw.text((1400, 125), "540888", fill=(210, 20, 20))
    draw.text((140, 505), "PUBLIC VIN: 1HGCM82633A004352", fill=(0, 0, 0))
    draw.text((140, 1625), "DATE OF INSPECTION OF RECORDS: 12/10/2026", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def snapshot_tree(root: Path) -> set[tuple[str, int, float]]:
    return {
        (str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime)
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


def main() -> int:
    port = os.getenv("WORKER_PORT", "47822")
    default_url = f"http://127.0.0.1:{port}"
    url = (sys.argv[1] if len(sys.argv) > 1 else os.getenv("BENCHMARK_WORKER_URL", default_url))
    url = url.rstrip("/")
    token = os.getenv("INFERENCE_AUTH_TOKEN", "")
    if not token:
        print("ERROR: Set INFERENCE_AUTH_TOKEN in .env before running benchmark.", file=sys.stderr)
        return 1

    worker_dir = REPO_ROOT / "inference-worker"
    before = snapshot_tree(worker_dir)
    png_bytes = build_synthetic_tr13b_png()

    print(f"Benchmarking worker at {url}/v1/extract-page ...")
    t0 = time.perf_counter()
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(
            f"{url}/v1/extract-page",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("synthetic_tr13b.png", png_bytes, "image/png")},
            data={"kind_hint": "TR-13B"},
        )
    elapsed = time.perf_counter() - t0
    after = snapshot_tree(worker_dir)

    print(f"HTTP {resp.status_code} in {elapsed:.2f}s")
    print(f"Disk writes inside inference-worker/: {len(after - before)} files")
    if resp.status_code != 200 or after != before:
        print(resp.text)
        return 1
    fields = resp.json().get("fields", {})
    print(
        f"Extracted synthetic TR-13B -> control_number={fields.get('control_number')!r}, "
        f"public_vin={fields.get('public_vin')!r}, "
        f"records_date={fields.get('records_inspection_date')!r}"
    )
    print("Benchmark passed with zero disk writes!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
