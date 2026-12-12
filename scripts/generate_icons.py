"""Generate crisp multi-resolution document-inspection icons for EXE, tray, and extension (#31).

Runs 100% offline using Pillow with 4x supersampling for clean anti-aliased edges at every size.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent


def render_document_icon(size: int = 256) -> Image.Image:
    """Render a crisp folded inspection-document icon with form lines and green check badge."""
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded navy-blue app tile backdrop (subtle high-contrast framing on light & dark taskbars)
    pad = int(s * 0.05)
    tile_radius = int(s * 0.22)
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=tile_radius,
        fill=(23, 55, 118, 255),
        outline=(59, 130, 246, 255),
        width=max(2, int(s * 0.018)),
    )

    # Crisp white folded-corner document sheet inside the tile
    doc_l = int(s * 0.21)
    doc_t = int(s * 0.14)
    doc_r = int(s * 0.74)
    doc_b = int(s * 0.85)
    fold = int(s * 0.15)
    doc_rad = int(s * 0.04)

    # Main document polygon (folded top-right corner)
    doc_poly = [
        (doc_l + doc_rad, doc_t),
        (doc_r - fold, doc_t),
        (doc_r, doc_t + fold),
        (doc_r, doc_b - doc_rad),
        (doc_r - doc_rad, doc_b),
        (doc_l + doc_rad, doc_b),
        (doc_l, doc_b - doc_rad),
        (doc_l, doc_t + doc_rad),
    ]
    draw.polygon(doc_poly, fill=(248, 250, 252, 255))
    # Subtle outline around sheet
    draw.line(doc_poly + [doc_poly[0]], fill=(203, 213, 225, 255), width=max(2, int(s * 0.01)))

    # Folded corner triangle (cool slate-blue tint)
    fold_poly = [
        (doc_r - fold, doc_t),
        (doc_r - fold, doc_t + fold),
        (doc_r, doc_t + fold),
    ]
    draw.polygon(fold_poly, fill=(191, 219, 254, 255))

    # Accent header bar on top of the document (looks like an official form header)
    bar_l = int(s * 0.28)
    bar_t = int(s * 0.24)
    bar_r = int(s * 0.54)
    bar_h = max(4, int(s * 0.048))
    draw.rounded_rectangle(
        [bar_l, bar_t, bar_r, bar_t + bar_h],
        radius=bar_h // 2,
        fill=(37, 99, 235, 255),
    )

    # Clean document form lines
    line_h = max(3, int(s * 0.036))
    line_specs = [
        (0.36, 0.28, 0.66),
        (0.46, 0.28, 0.66),
        (0.56, 0.28, 0.60),
        (0.66, 0.28, 0.52),
    ]
    for y_frac, x1_frac, x2_frac in line_specs:
        y = int(s * y_frac)
        draw.rounded_rectangle(
            [int(s * x1_frac), y, int(s * x2_frac), y + line_h],
            radius=line_h // 2,
            fill=(100, 116, 139, 255),
        )

    # Verification emerald badge overlapping bottom-right corner
    cx, cy = int(s * 0.72), int(s * 0.73)
    br = int(s * 0.19)
    ring_w = max(3, int(s * 0.025))
    # Dark outer ring for crisp separation from white sheet
    draw.ellipse(
        [cx - br - ring_w, cy - br - ring_w, cx + br + ring_w, cy + br + ring_w],
        fill=(23, 55, 118, 255),
    )
    draw.ellipse([cx - br, cy - br, cx + br, cy + br], fill=(22, 163, 74, 255))

    # Crisp white checkmark inside badge
    chk_w = max(4, int(s * 0.048))
    p1 = (cx - int(br * 0.45), cy + int(br * 0.02))
    p2 = (cx - int(br * 0.10), cy + int(br * 0.36))
    p3 = (cx + int(br * 0.48), cy - int(br * 0.32))
    draw.line([p1, p2, p3], fill=(255, 255, 255, 255), width=chk_w, joint="curve")
    # Rounded end caps on checkmark
    cap_r = chk_w // 2
    for px, py in (p1, p2, p3):
        draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    assets_dir = ROOT / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    ext_icons_dir = ROOT / "browser-extension" / "icons"
    ext_icons_dir.mkdir(parents=True, exist_ok=True)

    master = render_document_icon(256)
    master.save(assets_dir / "app-icon.png", format="PNG")

    # Multi-resolution Windows .ico (16..256)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(assets_dir / "app-icon.ico", format="ICO", sizes=ico_sizes)

    # Extension toolbar & management icons
    for px in (16, 32, 48, 128):
        icon = render_document_icon(px)
        icon.save(ext_icons_dir / f"icon-{px}.png", format="PNG")

    print("Generated assets/app-icon.{ico,png} and browser-extension/icons/icon-*.png")


if __name__ == "__main__":
    main()
