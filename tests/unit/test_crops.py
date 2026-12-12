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
    # Registered bbox shifts down cleanly with the shifted table frame (public_vin 0.213 -> ~0.243)
    assert crops["control_number"].bbox[1] > 0.100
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
