"""In-memory Pillow/NumPy field cropper, ink auto-registration & Red Control # booster (#5, #20)."""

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

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class CropBytesResult:
    """In-memory PNG bytes and exact page-space bbox for a cropped field region."""

    field: str
    bbox: BBox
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


def detect_ink_content_box(image: Image.Image, edge_ignore_frac: float = 0.015) -> BBox | None:
    """Detect the normalized [x1, y1, x2, y2] ink content frame of a rendered/scanned form.

    Ignores outer scanner border shadows (edge_ignore_frac) and isolated dust specks,
    returning None if the page is blank or lacks a plausible full-form ink extent.
    """
    rgb = image.convert("RGB")
    # Downscale slightly for blazing-fast (<5ms) content detection
    max_dim = 900
    w, h = rgb.size
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        small = rgb.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BOX)
    else:
        small = rgb

    sw, sh = small.size
    arr = np.asarray(small, dtype=np.uint8)
    ink = arr.min(axis=2) < 205

    # Ignore outermost scanner edge shadow strips
    mx = max(1, int(sw * edge_ignore_frac))
    my = max(1, int(sh * edge_ignore_frac))
    if sw > 2 * mx + 10 and sh > 2 * my + 10:
        ink[:my, :] = False
        ink[sh - my :, :] = False
        ink[:, :mx] = False
        ink[:, sw - mx :] = False

    row_thresh = max(4, int(sw * 0.008))
    col_thresh = max(4, int(sh * 0.008))
    ys = np.where(ink.sum(axis=1) >= row_thresh)[0]
    xs = np.where(ink.sum(axis=0) >= col_thresh)[0]
    if len(xs) < 2 or len(ys) < 2:
        return None

    x1 = float(xs[0]) / sw
    y1 = float(ys[0]) / sh
    x2 = float(xs[-1] + 1) / sw
    y2 = float(ys[-1] + 1) / sh

    # Sanity guard: only auto-register if ink spans a realistic form extent (>= 55% width & height)
    if (x2 - x1) < 0.55 or (y2 - y1) < 0.55:
        return None
    return (x1, y1, x2, y2)


def map_bbox_to_content_box(
    bbox: BBox,
    template_content_box: BBox,
    page_content_box: BBox,
) -> BBox:
    """Map normalized template bbox onto a shifted/scaled scanned page's ink content frame."""
    tx1, ty1, tx2, ty2 = template_content_box
    px1, py1, px2, py2 = page_content_box
    tw = max(1e-6, tx2 - tx1)
    th = max(1e-6, ty2 - ty1)
    pw = max(1e-6, px2 - px1)
    ph = max(1e-6, py2 - py1)

    bx1, by1, bx2, by2 = bbox
    nx1 = px1 + ((bx1 - tx1) / tw) * pw
    ny1 = py1 + ((by1 - ty1) / th) * ph
    nx2 = px1 + ((bx2 - tx1) / tw) * pw
    ny2 = py1 + ((by2 - ty1) / th) * ph

    return (
        max(0.0, min(0.99, nx1)),
        max(0.0, min(0.99, ny1)),
        max(0.01, min(1.0, nx2)),
        max(0.01, min(1.0, ny2)),
    )


def clamp_padded_bbox(bbox: BBox, pad: float = 0.0) -> BBox:
    x1, y1, x2, y2 = bbox
    return (
        max(0.0, min(0.99, x1 - pad)),
        max(0.0, min(0.99, y1 - pad)),
        max(0.01, min(1.0, x2 + pad)),
        max(0.01, min(1.0, y2 + pad)),
    )


def crop_normalized_region(
    image: Image.Image,
    bbox: BBox,
    pad: float = 0.0,
) -> Image.Image:
    """Crop a normalized [x1, y1, x2, y2] box from a PIL RGB image strictly in RAM."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    x1, y1, x2, y2 = clamp_padded_bbox(bbox, pad=pad)
    left = max(0, min(width - 1, int(round(x1 * width))))
    top = max(0, min(height - 1, int(round(y1 * height))))
    right = max(left + 1, min(width, int(round(x2 * width))))
    bottom = max(top + 1, min(height, int(round(y2 * height))))
    return rgb.crop((left, top, right, bottom))


def boost_red_ink(image: Image.Image) -> Image.Image:
    """Isolate red-ink glyphs (such as TR-13B's top-right Control Number) using R - max(G, B)."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    red = rgb[:, :, 0]
    green = rgb[:, :, 1]
    blue = rgb[:, :, 2]

    redness = np.clip(red - np.maximum(green, blue), 0, 255).astype(np.float32)
    peak = float(redness.max())
    if peak >= 15.0:
        scaled = np.clip((redness / peak) * 255.0, 0, 255)
        enhanced = np.where(scaled < 32.0, 0.0, scaled)
        gray = (255.0 - enhanced).astype(np.uint8)
    else:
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
    auto_register: bool = True,
) -> dict[str, CropBytesResult]:
    """Slice template regions from a rendered/scanned page with ink-frame auto-registration.

    Returns exact page-space normalized bboxes so UI red-box overlays match snippets 1:1.
    """
    tpl = load_form_template(template_name)
    page_spec: dict[str, Any] = tpl.get("pages", {}).get(str(page_index), {})
    raw_tpl_cbox = tpl.get("content_boxes", {}).get(str(page_index))
    tpl_cbox: BBox | None = (
        (
            float(raw_tpl_cbox[0]),
            float(raw_tpl_cbox[1]),
            float(raw_tpl_cbox[2]),
            float(raw_tpl_cbox[3]),
        )
        if raw_tpl_cbox
        else None
    )
    page_cbox = detect_ink_content_box(image) if (auto_register and tpl_cbox) else None

    results: dict[str, CropBytesResult] = {}
    for field_name, spec in page_spec.items():
        if fields is not None and field_name not in fields:
            continue
        raw_bbox = spec["bbox"]
        bbox: BBox = (
            float(raw_bbox[0]),
            float(raw_bbox[1]),
            float(raw_bbox[2]),
            float(raw_bbox[3]),
        )
        effective_bbox = (
            map_bbox_to_content_box(bbox, tpl_cbox, page_cbox)
            if (tpl_cbox and page_cbox)
            else bbox
        )
        crop_img = crop_normalized_region(image, effective_bbox)
        enhanced_bytes: bytes | None = None
        if spec.get("red_boost"):
            enhanced_bytes = image_to_png_bytes(boost_red_ink(crop_img))
        results[field_name] = CropBytesResult(
            field=field_name,
            bbox=effective_bbox,
            png_bytes=image_to_png_bytes(crop_img),
            enhanced_png_bytes=enhanced_bytes,
        )
    return results


def extract_dynamic_crops(
    image: Image.Image,
    field_bboxes: dict[str, BBox],
    pad: float = 0.012,
) -> dict[str, CropBytesResult]:
    """Crop dynamic [x1, y1, x2, y2] regions returned by the VLM for titles/receipts/old forms."""
    results: dict[str, CropBytesResult] = {}
    for field_name, bbox in field_bboxes.items():
        x1, y1, x2, y2 = bbox
        # Tolerate 0..1000 Qwen2.5-VL coordinate space if model ever outputs pixel-thousandths
        if max(x1, y1, x2, y2) > 1.5:
            x1, y1, x2, y2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
        if x2 <= x1 or y2 <= y1:
            continue
        padded = clamp_padded_bbox((x1, y1, x2, y2), pad=pad)
        crop_img = crop_normalized_region(image, padded)
        results[field_name] = CropBytesResult(
            field=field_name,
            bbox=padded,
            png_bytes=image_to_png_bytes(crop_img),
        )
    return results
