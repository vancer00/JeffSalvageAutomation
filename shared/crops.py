"""In-memory Pillow/NumPy field cropper & TR-13B red-ink Control Number booster (Issue #5)."""

from __future__ import annotations

import base64
import io
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class CropBytesResult:
    """In-memory PNG bytes for a cropped field region (+ optional red-boosted PNG)."""

    field: str
    bbox: tuple[float, float, float, float]
    png_bytes: bytes
    enhanced_png_bytes: bytes | None = None


def resolve_forms_dir() -> Path:
    """Locate forms/ cleanly in both source checkouts and PyInstaller frozen executables."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "forms"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent.parent / "forms"


def load_form_template(template_name: str) -> dict[str, Any]:
    """Load a normalized bounding-box template JSON (e.g. 'tr13a_0826' or 'tr13b_0417')."""
    filename = template_name if template_name.endswith(".json") else f"{template_name}.json"
    path = resolve_forms_dir() / filename
    if not path.exists():
        raise FileNotFoundError(f"Form template not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def crop_normalized_region(
    image: Image.Image,
    bbox: tuple[float, float, float, float],
    pad: float = 0.0,
) -> Image.Image:
    """Crop a normalized [x1, y1, x2, y2] box from a PIL RGB image strictly in RAM."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    x1, y1, x2, y2 = bbox
    left = max(0, min(width - 1, int(round((x1 - pad) * width))))
    top = max(0, min(height - 1, int(round((y1 - pad) * height))))
    right = max(left + 1, min(width, int(round((x2 + pad) * width))))
    bottom = max(top + 1, min(height, int(round((y2 + pad) * height))))
    return rgb.crop((left, top, right, bottom))


def boost_red_ink(image: Image.Image) -> Image.Image:
    """Isolate red-ink glyphs (such as TR-13B's top-right Control Number) using R - max(G, B).

    Returns a high-contrast RGB image with dark crisp digits on a clean white background,
    eliminating black form borders and grayscale scan noise.
    """
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    red = rgb[:, :, 0]
    green = rgb[:, :, 1]
    blue = rgb[:, :, 2]

    redness = np.clip(red - np.maximum(green, blue), 0, 255).astype(np.float32)
    peak = float(redness.max())
    if peak >= 15.0:
        # Normalize redness signal to 0..255 and invert so red ink becomes crisp dark text on white
        scaled = np.clip((redness / peak) * 255.0, 0, 255)
        # Apply gentle contrast curve to push weak background tint straight to white
        enhanced = np.where(scaled < 32.0, 0.0, scaled)
        gray = (255.0 - enhanced).astype(np.uint8)
    else:
        # Fallback for grayscale scans where red ink was scanned monochrome
        lum = (0.299 * red + 0.587 * green + 0.114 * blue).astype(np.uint8)
        gray = lum

    stacked = np.stack([gray, gray, gray], axis=-1)
    return Image.fromarray(stacked, mode="RGB")


def image_to_png_bytes(image: Image.Image) -> bytes:
    """Serialize a PIL image to PNG bytes entirely in RAM."""
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def image_to_base64_png(image: Image.Image) -> str:
    """Encode a PIL image as a base64 PNG string strictly in RAM."""
    return base64.b64encode(image_to_png_bytes(image)).decode("ascii")


def extract_template_crops(
    image: Image.Image,
    template_name: str,
    page_index: int = 0,
    fields: list[str] | None = None,
) -> dict[str, CropBytesResult]:
    """Slice all (or requested) template regions from a rendered page strictly in RAM."""
    tpl = load_form_template(template_name)
    page_spec: dict[str, Any] = tpl.get("pages", {}).get(str(page_index), {})
    results: dict[str, CropBytesResult] = {}

    for field_name, spec in page_spec.items():
        if fields is not None and field_name not in fields:
            continue
        raw_bbox = spec["bbox"]
        bbox = (float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]), float(raw_bbox[3]))
        crop_img = crop_normalized_region(image, bbox)
        enhanced_bytes: bytes | None = None
        if spec.get("red_boost"):
            enhanced_bytes = image_to_png_bytes(boost_red_ink(crop_img))
        results[field_name] = CropBytesResult(
            field=field_name,
            bbox=bbox,
            png_bytes=image_to_png_bytes(crop_img),
            enhanced_png_bytes=enhanced_bytes,
        )
    return results


def extract_dynamic_crops(
    image: Image.Image,
    field_bboxes: dict[str, tuple[float, float, float, float]],
    pad: float = 0.008,
) -> dict[str, CropBytesResult]:
    """Crop dynamic [x1, y1, x2, y2] regions returned by the VLM for receipts/titles/old forms."""
    results: dict[str, CropBytesResult] = {}
    for field_name, bbox in field_bboxes.items():
        x1, y1, x2, y2 = bbox
        if x2 <= x1 or y2 <= y1:
            continue
        crop_img = crop_normalized_region(image, (x1, y1, x2, y2), pad=pad)
        results[field_name] = CropBytesResult(
            field=field_name,
            bbox=(x1, y1, x2, y2),
            png_bytes=image_to_png_bytes(crop_img),
        )
    return results
