"""Unit tests for TR-13A / TR-13B template crop maps and Red Control # booster (Issue #5)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw

from shared.crops import (
    boost_red_ink,
    extract_dynamic_crops,
    extract_template_crops,
    load_form_template,
)
from shared.schemas import FEDERAL_THEFT_PARTS


def _synthetic_color_page(width: int = 1200, height: int = 1550) -> Image.Image:
    """Create an in-memory color test page with black border and red Control # in TR-13B region."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Draw black form box border and red control number stripe in top-right (x: 0.80..0.955)
    draw.rectangle([970, 70, 1140, 140], outline=(10, 10, 10), width=4)
    draw.rectangle([1000, 88, 1110, 120], fill=(215, 25, 25))
    return img


def test_templates_cover_all_pages_and_14_theft_parts() -> None:
    t13a = load_form_template("tr13a_0826")
    assert t13a["page_count"] == 3
    assert {"0", "1", "2"}.issubset(t13a["pages"].keys())
    assert "owner_name_and_dln" in t13a["pages"]["0"]
    assert "major_parts_table" in t13a["pages"]["1"]
    assert "mechanic_1_cert_number" in t13a["pages"]["2"]
    assert "mechanic_2_cert_number" in t13a["pages"]["2"]

    t13b = load_form_template("tr13b_0417")
    assert t13b["page_count"] == 1
    p0 = t13b["pages"]["0"]
    assert p0["control_number"]["red_boost"] is True
    for key, _ in FEDERAL_THEFT_PARTS:
        assert f"part_{key}" in p0


def test_red_ink_booster_isolates_red_and_suppresses_black_borders() -> None:
    page = _synthetic_color_page()
    crops = extract_template_crops(page, "tr13b_0417", page_index=0, fields=["control_number"])
    ctrl = crops["control_number"]
    assert ctrl.png_bytes.startswith(b"\x89PNG")
    assert ctrl.enhanced_png_bytes is not None
    assert ctrl.enhanced_png_bytes.startswith(b"\x89PNG")

    boosted_img = Image.open(io.BytesIO(ctrl.enhanced_png_bytes)).convert("RGB")
    arr = np.asarray(boosted_img)
    # Center pixel (originally red ink) should now be dark (< 50)
    cy, cx = arr.shape[0] // 2, arr.shape[1] // 2
    assert int(arr[cy, cx, 0]) < 50
    # Top-left corner (originally white/black border) should be clean white (> 230)
    assert int(arr[2, 2, 0]) > 230


def test_red_ink_booster_grayscale_fallback() -> None:
    gray = Image.new("RGB", (200, 80), (250, 250, 250))
    draw = ImageDraw.Draw(gray)
    draw.rectangle([40, 20, 160, 60], fill=(30, 30, 30))
    out = boost_red_ink(gray)
    arr = np.asarray(out)
    assert int(arr[40, 100, 0]) < 50
    assert int(arr[5, 5, 0]) > 230


def test_extract_all_tr13a_pages_and_dynamic_crops_in_ram() -> None:
    page = _synthetic_color_page()
    for pg_idx in (0, 1, 2):
        crops = extract_template_crops(page, "tr13a_0826", page_index=pg_idx)
        assert len(crops) >= 8
        for item in crops.values():
            assert item.png_bytes.startswith(b"\x89PNG")

    dyn = extract_dynamic_crops(
        page,
        {
            "receipt_part_1": (0.1, 0.2, 0.6, 0.3),
            "qwen_1000_scale": (100.0, 200.0, 500.0, 300.0),
            "bad": (0.5, 0.5, 0.2, 0.2),
        },
    )
    assert "receipt_part_1" in dyn
    assert "qwen_1000_scale" in dyn
    assert dyn["qwen_1000_scale"].bbox[0] < 0.15
    assert "bad" not in dyn


def test_scanner_margin_shift_and_shrink_to_fit_auto_registration() -> None:
    """Verify ink content-box auto-registration cancels out scanner shift & scaling (#20)."""
    from shared.crops import detect_ink_content_box

    # Create a 1200x1550 scanned page where TR-13B's table frame is shrunk to 90% & shifted down 4%
    width, height = 1200, 1550
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Outer table frame shifted down & scaled: x in [0.10, 0.89], y in [0.148, 0.885]
    fx1, fy1 = int(width * 0.10), int(height * 0.148)
    fx2, fy2 = int(width * 0.89), int(height * 0.885)
    draw.rectangle([fx1, fy1, fx2, fy2], outline=(20, 20, 20), width=4)

    cbox = detect_ink_content_box(img)
    assert cbox is not None
    assert abs(cbox[0] - 0.10) < 0.015
    assert abs(cbox[1] - 0.148) < 0.015

    crops = extract_template_crops(
        img, "tr13b_0417", page_index=0, fields=["control_number", "public_vin"], auto_register=True
    )
    # control_number sits ABOVE the outer table frame (0.048 vs 0.1077), so projecting through
    # tpl_frame -> page_frame places it accurately above the shifted frame y1=0.148 (~0.094).
    assert 0.088 <= crops["control_number"].bbox[1] <= 0.105
    assert crops["public_vin"].bbox[1] > 0.235


def test_pdf_text_layer_anchoring_and_thin_vlm_bbox_value_padding() -> None:
    """Verify PDF text-layer label anchoring handles shifted/older revisions cleanly (#29)."""
    page = _synthetic_color_page()
    # Simulate an older TR-13A where "Vehicle identification number:" shifted down by +6%
    shifted_lines = [
        {"text": "Owner's name and driver's license number:", "bbox": (0.058, 0.360, 0.48, 0.376)},
        {"text": "Vehicle identification number:", "bbox": (0.247, 0.448, 0.474, 0.464)},
    ]
    crops = extract_template_crops(
        page,
        "tr13a_0826",
        page_index=0,
        fields=["owner_name_and_dln", "vin"],
        text_lines=shifted_lines,
    )
    # Crop must anchor directly to the shifted label y0 and extend below y1 to cover the value
    assert 0.350 <= crops["owner_name_and_dln"].bbox[1] <= 0.362
    assert crops["owner_name_and_dln"].bbox[3] >= 0.398
    assert 0.438 <= crops["vin"].bbox[1] <= 0.450
    assert crops["vin"].bbox[3] >= 0.488

    # Thin VLM bbox around a label must expand generously downward so the value below is visible
    dyn = extract_dynamic_crops(page, {"title_state": (0.10, 0.05, 0.35, 0.07)})
    assert dyn["title_state"].bbox[3] >= 0.095


def test_real_300dpi_tr13b_frame_detection_and_anchor_proximity_guard() -> None:
    """Ensure 300-DPI thin borders aren't eroded and 'AGENCY' doesn't snap to top row (#58)."""
    from pathlib import Path

    import pymupdf

    from shared.crops import detect_table_frame_box

    pdf_path = Path("forms/templates/TR-13B_0417_blank.pdf")
    doc = pymupdf.open(str(pdf_path))
    page = doc[0]
    w, h = page.rect.width, page.rect.height
    pix = page.get_pixmap(dpi=300)
    img = Image.open(io.BytesIO(pix.tobytes("png")))

    frame = detect_table_frame_box(img)
    assert frame is not None
    assert abs(frame[3] - 0.9268) < 0.015, f"Bottom outer border drifted: {frame}"

    text_lines = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            txt = "".join(sp["text"] for sp in ln["spans"]).strip()
            bx0, by0, bx1, by1 = ln["bbox"]
            if txt:
                text_lines.append(
                    {"text": txt, "bbox": (bx0 / w, by0 / h, bx1 / w, by1 / h)}
                )

    crops = extract_template_crops(
        img,
        "tr13b_0417",
        page_index=0,
        fields=["officer_agency", "officer_rank", "part_hood", "inspection_street"],
        text_lines=text_lines,
    )
    # officer_agency must anchor near y=0.783, NOT 'COLLECTED BY AGENCY' at y=0.122
    assert crops["officer_agency"].bbox[1] > 0.74
    assert crops["officer_rank"].bbox[1] > 0.74
    assert 0.40 <= crops["part_hood"].bbox[1] <= 0.44
    assert 0.73 <= crops["inspection_street"].bbox[1] <= 0.78


def test_boost_red_ink_ignores_single_warm_noise_pixel_on_grayscale() -> None:
    """A single warm dust pixel must NOT trigger red-ink isolation and blank B&W digits (#58)."""
    gray = Image.new("RGB", (200, 80), (250, 250, 250))
    draw = ImageDraw.Draw(gray)
    draw.rectangle([40, 20, 160, 60], fill=(25, 25, 25))
    gray.putpixel((2, 2), (240, 180, 180))  # 1 warm noise pixel
    out = boost_red_ink(gray)
    arr = np.asarray(out)
    # Black digits must stay dark (< 50), not wiped to white
    assert int(arr[40, 100, 0]) < 50
    assert int(arr[5, 5, 0]) > 230


def test_extract_dynamic_crops_skips_non_finite_coords() -> None:
    page = _synthetic_color_page()
    dyn = extract_dynamic_crops(
        page,
        {
            "nan_box": (float("nan"), 0.1, 0.5, 0.5),
            "inf_box": (0.1, 0.1, float("inf"), 0.5),
        },
    )
    assert dyn == {}


def test_deskew_image_straightens_tilted_page_and_skips_level_page() -> None:
    from shared.crops import deskew_image, encode_jpeg_bytes

    level = Image.new("RGB", (900, 1100), (255, 255, 255))
    draw = ImageDraw.Draw(level)
    for y in range(120, 980, 70):
        draw.line([(80, y), (820, y)], fill=(20, 20, 20), width=5)

    # Already-level page stays unchanged (fast no-op)
    assert deskew_image(level) is level

    # Tilted by -1.5° -> projection variance increases sharply after deskew_image()
    tilted = level.rotate(-1.5, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    fixed = deskew_image(tilted)
    before_var = float(np.var((np.asarray(tilted.convert("L")) < 180).sum(axis=1)))
    after_var = float(np.var((np.asarray(fixed.convert("L")) < 180).sum(axis=1)))
    assert after_var > before_var * 1.2

    jpeg = encode_jpeg_bytes(fixed, max_dim=600, quality=85)
    assert jpeg[:3] == b"\xff\xd8\xff"
    with Image.open(io.BytesIO(jpeg)) as reopened:
        assert max(reopened.size) == 600
