"""In-memory Pillow/NumPy field cropper, landmark alignment & Red Control booster (#5, #20, #29)."""

from __future__ import annotations

import base64
import io
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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


def _downscale_rgb(image: Image.Image, max_dim: int = 900) -> Image.Image:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    w, h = rgb.size
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        return rgb.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BOX)
    return rgb


def detect_ink_content_box(image: Image.Image, edge_ignore_frac: float = 0.015) -> BBox | None:
    """Detect the normalized [x1, y1, x2, y2] ink content frame of a rendered/scanned form.

    Ignores outer scanner border shadows (edge_ignore_frac) and isolated dust specks,
    returning None if the page is blank or lacks a plausible full-form ink extent.
    """
    small = _downscale_rgb(image, max_dim=900)
    sw, sh = small.size
    import numpy as np

    arr = np.asarray(small, dtype=np.uint8)
    ink = arr.min(axis=2) < 205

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

    if (x2 - x1) < 0.55 or (y2 - y1) < 0.55:
        return None
    return (x1, y1, x2, y2)


def detect_tr13a_gray_banners(image: Image.Image) -> tuple[float, float] | None:
    """Detect the two full-width light-gray Part 1 & Part 2 section banners on TR-13A Page 1.

    Immune to clipped footers, punch holes, or print-to-PDF top timestamps because both
    banners sit safely in the interior (y ~ 0.22..0.60) and span >70% of the page width.
    """
    small = _downscale_rgb(image, max_dim=800)
    sw, sh = small.size
    import numpy as np

    arr = np.asarray(small, dtype=np.int16)
    lum = (arr[:, :, 0] + arr[:, :, 1] + arr[:, :, 2]) / 3.0
    spread = arr.max(axis=2) - arr.min(axis=2)

    # Light-gray banner fill (excluding white background >244 and dark ink <165)
    is_gray = (lum >= 170) & (lum <= 242) & (spread <= 20)
    row_frac = is_gray.mean(axis=1)

    # Find contiguous horizontal bands spanning at least 60% of the page width
    band_rows = np.where(row_frac >= 0.60)[0]
    if len(band_rows) < 4:
        return None

    bands: list[tuple[float, float]] = []
    start = int(band_rows[0])
    prev = start
    for r in band_rows[1:]:
        ri = int(r)
        if ri > prev + 3:
            if prev - start >= 3:
                bands.append((start / sh, (prev + 1) / sh))
            start = ri
        prev = ri
    if prev - start >= 3:
        bands.append((start / sh, (prev + 1) / sh))

    # Match the Part 1 banner (y in 0.18..0.42) and Part 2 banner (y in 0.40..0.68)
    # separated by ~0.16..0.30 of page height
    best_pair: tuple[float, float] | None = None
    best_err = 999.0
    for i in range(len(bands)):
        c1 = 0.5 * (bands[i][0] + bands[i][1])
        if not (0.18 <= c1 <= 0.42):
            continue
        for j in range(i + 1, len(bands)):
            c2 = 0.5 * (bands[j][0] + bands[j][1])
            sep = c2 - c1
            if 0.16 <= sep <= 0.30:
                err = abs(sep - 0.222) + 0.3 * abs(c1 - 0.289)
                if err < best_err:
                    best_err = err
                    best_pair = (c1, c2)
    return best_pair


def detect_table_frame_box(image: Image.Image) -> BBox | None:
    """Detect the heavy black outer grid rectangle on forms like TR-13B (immune to footer clip).

    Uses block min-pooling before downscaling so thin 1px outer borders at 300 DPI are preserved
    instead of being washed out by BOX averaging.
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    w, h = rgb.size
    if w < 20 or h < 20:
        return None
    import numpy as np

    arr = np.asarray(rgb, dtype=np.uint8)
    gray = arr.min(axis=2)

    block = max(1, int(math.ceil(max(w, h) / 800)))
    if block > 1:
        pad_h = (block - (h % block)) % block
        pad_w = (block - (w % block)) % block
        if pad_h or pad_w:
            gray = np.pad(gray, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=255)
        nh = gray.shape[0] // block
        nw = gray.shape[1] // block
        pooled = gray.reshape(nh, block, nw, block).min(axis=(1, 3))
    else:
        pooled = gray

    dark = pooled < 130

    # Long horizontal rules (>65% page width) and vertical rules (>55% page height)
    eff_w = w / block
    eff_h = h / block
    h_rules = np.where(dark.sum(axis=1) >= eff_w * 0.65)[0]
    v_rules = np.where(dark.sum(axis=0) >= eff_h * 0.55)[0]
    if len(h_rules) < 2 or len(v_rules) < 2:
        return None

    x1 = max(0.0, float(v_rules[0] * block) / w)
    x2 = min(1.0, float((v_rules[-1] + 1) * block) / w)
    y1 = max(0.0, float(h_rules[0] * block) / h)
    y2 = min(1.0, float((h_rules[-1] + 1) * block) / h)
    if (x2 - x1) < 0.65 or (y2 - y1) < 0.60:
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


def _map_bbox_with_banner_y(
    bbox: BBox,
    tpl_banners: tuple[float, float],
    page_banners: tuple[float, float],
    tpl_cbox: BBox | None,
    page_cbox: BBox | None,
) -> BBox:
    """Map x from horizontal content bounds and y directly from internal Part 1/Part 2 banners."""
    bx1, by1, bx2, by2 = bbox
    if tpl_cbox and page_cbox:
        tw = max(1e-6, tpl_cbox[2] - tpl_cbox[0])
        pw = max(1e-6, page_cbox[2] - page_cbox[0])
        nx1 = page_cbox[0] + ((bx1 - tpl_cbox[0]) / tw) * pw
        nx2 = page_cbox[0] + ((bx2 - tpl_cbox[0]) / tw) * pw
    else:
        nx1, nx2 = bx1, bx2

    tb1, tb2 = tpl_banners
    pb1, pb2 = page_banners
    sy = (pb2 - pb1) / max(1e-6, tb2 - tb1)
    # Guard against wild scale distortion
    if not (0.75 <= sy <= 1.25):
        sy = 1.0
    ny1 = pb1 + (by1 - tb1) * sy
    ny2 = pb1 + (by2 - tb1) * sy
    return (
        max(0.0, min(0.99, nx1)),
        max(0.0, min(0.99, ny1)),
        max(0.01, min(1.0, nx2)),
        max(0.01, min(1.0, ny2)),
    )


def _normalize_anchor_text(text: str) -> str:
    return text.lower().replace("\u2019", "'").replace("\u2018", "'")


def _anchor_bbox_from_text_lines(
    spec: dict[str, Any],
    fallback_bbox: BBox,
    text_lines: list[dict[str, Any]],
) -> BBox | None:
    """Locate a field's exact printed label in PDF text layer and frame the value zone below it."""
    phrases = spec.get("anchor_phrases")
    if not phrases or not text_lines:
        return None
    x_range = spec.get("anchor_x_range") or [0.0, 1.0]
    min_x, max_x = float(x_range[0]), float(x_range[1])
    occurrence = int(spec.get("anchor_occurrence", 0))
    value_below = float(spec.get("value_below", 0.032))
    pad_top = float(spec.get("pad_top", 0.004))
    max_dy = float(spec.get("anchor_max_dy", 0.12))

    compiled_phrases: list[re.Pattern[str]] = []
    for p in phrases:
        norm_p = _normalize_anchor_text(str(p).strip())
        if not norm_p:
            continue
        left_b = r"(?<!\w)" if norm_p[0].isalnum() else ""
        right_b = r"(?!\w)" if norm_p[-1].isalnum() else ""
        compiled_phrases.append(re.compile(f"{left_b}{re.escape(norm_p)}{right_b}"))
    if not compiled_phrases:
        return None

    fx1, fy1, fx2, _fy2 = fallback_bbox
    matches: list[tuple[float, float, float, float]] = []
    for ln in text_lines:
        txt = _normalize_anchor_text(str(ln.get("text", "")).strip())
        lb = ln.get("bbox")
        if not txt or not lb or len(lb) != 4:
            continue
        lx0, ly0, lx1, ly1 = float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3])
        if lx0 < min_x - 0.04 or lx0 > max_x + 0.04:
            continue
        if abs(ly0 - fy1) > max_dy:
            continue
        if any(pat.search(txt) for pat in compiled_phrases):
            matches.append((lx0, ly0, lx1, ly1))

    if not matches:
        return None
    matches.sort(key=lambda b: (b[1], b[0]))
    if occurrence >= len(matches):
        return None

    lx0, ly0, _lx1, ly1 = matches[occurrence]
    ny1 = max(0.0, ly0 - pad_top)
    ny2 = min(1.0, ly1 + value_below)
    # Ensure left edge never cuts off the detected label start
    nx1 = max(0.0, min(fx1, lx0 - 0.008))
    nx2 = min(1.0, max(fx2, nx1 + 0.06))
    if ny2 <= ny1 + 0.008:
        return None
    return (nx1, ny1, nx2, ny2)


def refine_bbox_for_value_below(
    image: Image.Image,
    bbox: BBox,
    max_expand_down: float = 0.016,
) -> BBox:
    """Expand bottom edge slightly downward if handwriting/value strokes cross near y2 (#29)."""
    x1, y1, x2, y2 = bbox
    height_frac = y2 - y1
    # Only apply to single-row fields (avoid multi-line textareas or full tables)
    if height_frac <= 0.015 or height_frac >= 0.095 or y2 >= 0.98:
        return bbox

    rgb = image if image.mode == "RGB" else image.convert("RGB")
    w, h = rgb.size
    left = max(0, min(w - 1, int(round(x1 * w))))
    right = max(left + 1, min(w, int(round(x2 * w))))
    top = max(0, min(h - 1, int(round(y1 * h))))
    probe_bottom = min(h, int(round(min(0.995, y2 + max_expand_down) * h)))
    cur_bottom = max(top + 2, min(probe_bottom, int(round(y2 * h))))
    if probe_bottom <= cur_bottom + 2 or right - left < 8:
        return bbox

    import numpy as np

    strip = np.asarray(rgb.crop((left, top, right, probe_bottom)), dtype=np.uint8)
    # Dark strokes (ignoring light gray shading > 185)
    dark = strip.min(axis=2) < 175
    row_density = dark.mean(axis=1)

    rel_cur = cur_bottom - top
    # Check if there is active ink right at the current bottom border (within last 3px),
    # ignoring solid full-width table horizontal border rules (>= 0.78 density)
    edge_band = row_density[max(0, rel_cur - 3) : min(len(row_density), rel_cur + 3)]
    if len(edge_band) == 0 or float(edge_band.max()) < 0.018 or float(edge_band.max()) >= 0.78:
        return bbox

    # Walk downward through the contiguous stroke band until a 3px whitespace gap or solid rule
    extra = 0
    gap = 0
    for idx in range(rel_cur, len(row_density)):
        if row_density[idx] >= 0.78:
            break
        if row_density[idx] >= 0.015:
            extra = idx - rel_cur + 1
            gap = 0
        else:
            gap += 1
            if gap >= 3:
                break

    if extra <= 0:
        return bbox
    new_y2 = min(0.995, (cur_bottom + extra + 3) / h)
    return (x1, y1, x2, max(y2, new_y2))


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
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    width, height = rgb.size
    x1, y1, x2, y2 = clamp_padded_bbox(bbox, pad=pad)
    left = max(0, min(width - 1, int(round(x1 * width))))
    top = max(0, min(height - 1, int(round(y1 * height))))
    right = max(left + 1, min(width, int(round(x2 * width))))
    bottom = max(top + 1, min(height, int(round(y2 * height))))
    return rgb.crop((left, top, right, bottom))


def boost_red_ink(image: Image.Image) -> Image.Image:
    """Isolate red-ink glyphs (such as TR-13B's top-right Control Number) using R - max(G, B).

    Uses a cluster/percentile threshold so a single warm scanner dust pixel never blanks out
    an otherwise monochrome/grayscale scan.
    """
    src = image if image.mode == "RGB" else image.convert("RGB")
    import numpy as np

    rgb = np.asarray(src, dtype=np.int16)
    red = rgb[:, :, 0]
    green = rgb[:, :, 1]
    blue = rgb[:, :, 2]

    redness = np.clip(red - np.maximum(green, blue), 0, 255).astype(np.float32)
    red_mask = redness >= 18.0
    min_red_pixels = max(10, int(redness.size * 0.0005))
    if int(red_mask.sum()) >= min_red_pixels:
        scale_peak = max(18.0, float(np.percentile(redness[red_mask], 95)))
        scaled = np.clip((redness / scale_peak) * 255.0, 0, 255)
        enhanced = np.where(scaled < 32.0, 0.0, scaled)
        gray = (255.0 - enhanced).astype(np.uint8)
    else:
        lum = (0.299 * red + 0.587 * green + 0.114 * blue).astype(np.uint8)
        gray = lum

    stacked = np.stack([gray, gray, gray], axis=-1)
    return Image.fromarray(stacked, mode="RGB")


def deskew_image(
    image: Image.Image,
    max_angle: float = 2.5,
    step: float = 0.25,
    min_correction_deg: float = 0.2,
) -> Image.Image:
    """Straighten slightly skewed scans in RAM using horizontal ink projection-profile variance."""
    import numpy as np

    rgb = image if image.mode == "RGB" else image.convert("RGB")
    small = rgb.convert("L")
    w, h = small.size
    scale = min(1.0, 900.0 / max(1, max(w, h)))
    if scale < 1.0:
        small = small.resize(
            (max(1, int(w * scale)), max(1, int(h * scale))),
            Image.Resampling.BOX,
        )
    arr = np.asarray(small, dtype=np.uint8)
    ink = (arr < 180).astype(np.float32)
    if float(ink.sum()) < 20.0:
        return rgb

    steps = int(round(max_angle / max(0.05, step)))
    best_angle = 0.0
    best_score = -1.0
    ink_u8 = (ink * 255).astype(np.uint8)
    for idx in range(-steps, steps + 1):
        angle = idx * step
        if angle == 0.0:
            rot = ink
        else:
            rot_im = Image.fromarray(ink_u8, mode="L").rotate(
                angle, resample=Image.Resampling.BILINEAR, fillcolor=0
            )
            rot = np.asarray(rot_im, dtype=np.float32) / 255.0
        row_proj = rot.sum(axis=1)
        score = float(np.var(row_proj))
        if score > best_score:
            best_score = score
            best_angle = angle

    if abs(best_angle) < min_correction_deg:
        return rgb
    return rgb.rotate(best_angle, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))


def encode_jpeg_bytes(
    image: Image.Image,
    max_dim: int = 1600,
    quality: int = 88,
) -> bytes:
    """Resize (if larger than max_dim) and JPEG-encode an RGB image strictly in RAM."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if max_dim > 0 and max(rgb.size) > max_dim:
        scale = max_dim / float(max(rgb.size))
        new_size = (
            max(1, int(round(rgb.width * scale))),
            max(1, int(round(rgb.height * scale))),
        )
        rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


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
    text_lines: list[dict[str, Any]] | None = None,
) -> dict[str, CropBytesResult]:
    """Slice template regions from a rendered/scanned page with 3-tier precision anchoring (#29).

    Tier 1: Exact PDF text-layer label anchoring (when embedded text lines are supplied).
    Tier 2: Internal structural landmarks (TR-13A gray Part 1/Part 2 banners or TR-13B outer table
            frame), falling back to aspect-guarded ink content-box registration.
    Tier 3: Downward value-zone refinement so handwriting below a label is never clipped.
    """
    tpl = load_form_template(template_name)
    page_key = str(page_index)
    page_spec: dict[str, Any] = tpl.get("pages", {}).get(page_key, {})

    raw_tpl_cbox = tpl.get("content_boxes", {}).get(page_key)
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

    # Tier 2A: TR-13A gray banners (immune to clipped bottom footer!)
    raw_tpl_banners = tpl.get("gray_banner_centers", {}).get(page_key)
    tpl_banners = (
        (float(raw_tpl_banners[0]), float(raw_tpl_banners[1])) if raw_tpl_banners else None
    )
    page_banners = detect_tr13a_gray_banners(image) if (auto_register and tpl_banners) else None

    # Tier 2B: TR-13B outer black table grid frame (immune to clipped bottom footer!)
    raw_tpl_frame = tpl.get("table_frame_box", {}).get(page_key)
    tpl_frame: BBox | None = (
        (
            float(raw_tpl_frame[0]),
            float(raw_tpl_frame[1]),
            float(raw_tpl_frame[2]),
            float(raw_tpl_frame[3]),
        )
        if raw_tpl_frame
        else None
    )
    page_frame = detect_table_frame_box(image) if (auto_register and tpl_frame) else None

    # Guard against outer-ink footer clipping shrinking y2 and pulling all crops upward!
    safe_page_cbox = page_cbox
    if tpl_cbox and page_cbox:
        tw = max(1e-6, tpl_cbox[2] - tpl_cbox[0])
        th = max(1e-6, tpl_cbox[3] - tpl_cbox[1])
        pw = page_cbox[2] - page_cbox[0]
        ph = page_cbox[3] - page_cbox[1]
        scale_x = pw / tw
        scale_y = ph / th
        # If vertical ink span shrank notably more than horizontal (>5% aspect drift),
        # keep horizontal scale so a clipped footer doesn't pull top fields upward!
        if abs(scale_y - scale_x) > 0.05 and scale_y < scale_x:
            safe_page_cbox = (
                page_cbox[0],
                page_cbox[1],
                page_cbox[2],
                min(0.995, page_cbox[1] + th * scale_x),
            )

    safe_page_frame = page_frame
    if tpl_frame and page_frame:
        ftw = max(1e-6, tpl_frame[2] - tpl_frame[0])
        fth = max(1e-6, tpl_frame[3] - tpl_frame[1])
        fpw = page_frame[2] - page_frame[0]
        fph = page_frame[3] - page_frame[1]
        f_scale_x = fpw / ftw
        f_scale_y = fph / fth
        if abs(f_scale_y - f_scale_x) > 0.05:
            safe_page_frame = (
                page_frame[0],
                page_frame[1],
                page_frame[2],
                min(0.995, page_frame[1] + fth * f_scale_x),
            )

    rgb_image = image if image.mode == "RGB" else image.convert("RGB")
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

        # Tier 2 baseline registration
        if tpl_banners and page_banners:
            effective_bbox = _map_bbox_with_banner_y(
                bbox, tpl_banners, page_banners, tpl_cbox, safe_page_cbox
            )
        elif tpl_frame and safe_page_frame:
            effective_bbox = map_bbox_to_content_box(bbox, tpl_frame, safe_page_frame)
        elif tpl_cbox and safe_page_cbox:
            effective_bbox = map_bbox_to_content_box(bbox, tpl_cbox, safe_page_cbox)
        else:
            effective_bbox = bbox

        # Tier 1 exact PDF text-layer override (handles ANY revision / margin / scale!)
        if text_lines:
            anchored = _anchor_bbox_from_text_lines(spec, effective_bbox, text_lines)
            if anchored is not None:
                effective_bbox = anchored

        # Tier 3 downward value-zone framing so strokes below the baseline aren't clipped
        if spec.get("value_below"):
            effective_bbox = refine_bbox_for_value_below(rgb_image, effective_bbox)

        crop_img = crop_normalized_region(rgb_image, effective_bbox)
        enhanced_bytes: bytes | None = None
        if spec.get("red_boost") or spec.get("red_ink_boost"):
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
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    results: dict[str, CropBytesResult] = {}
    for field_name, bbox in field_bboxes.items():
        if not bbox or len(bbox) != 4:
            continue
        x1, y1, x2, y2 = bbox
        if not all(math.isfinite(float(v)) for v in (x1, y1, x2, y2)):
            continue
        x1, y1, x2, y2 = float(x1), float(y1), float(x2), float(y2)
        # Tolerate 0..1000 Qwen2.5-VL coordinate space if model ever outputs pixel-thousandths
        if max(x1, y1, x2, y2) > 1.5:
            x1, y1, x2, y2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
        if x2 <= x1 or y2 <= y1:
            continue
        # If VLM drew a thin box hugging a label, expand generously downward to include value (#29)
        extra_down = 0.018 if (y2 - y1) < 0.045 else 0.004
        padded = (
            max(0.0, min(0.99, x1 - pad)),
            max(0.0, min(0.99, y1 - pad * 0.5)),
            max(0.01, min(1.0, x2 + pad)),
            max(0.01, min(1.0, y2 + pad + extra_down)),
        )
        crop_img = crop_normalized_region(rgb, padded)
        results[field_name] = CropBytesResult(
            field=field_name,
            bbox=padded,
            png_bytes=image_to_png_bytes(crop_img),
        )
    return results
