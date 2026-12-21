"""Offline automotive part synonym matcher & Stage A receipt reconciliation (Issue #22)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from shared.schemas import MajorComponentPartRow, ReceiptPartItem, StageAData

_SIDE_SYNONYMS: dict[str, str] = {
    "lh": "left",
    "l": "left",
    "lt": "left",
    "left": "left",
    "driver": "left",
    "drivers": "left",
    "drv": "left",
    "ds": "left",
    "rh": "right",
    "r": "right",
    "rt": "right",
    "right": "right",
    "passenger": "right",
    "passengers": "right",
    "pass": "right",
    "ps": "right",
}

_POS_SYNONYMS: dict[str, str] = {
    "frt": "front",
    "fr": "front",
    "f": "front",
    "front": "front",
    "rr": "rear",
    "bk": "rear",
    "back": "rear",
    "rear": "rear",
}

_COMBINED_SHORTHAND: dict[str, tuple[str, str]] = {
    "lf": ("left", "front"),
    "lhf": ("left", "front"),
    "lfr": ("left", "front"),
    "rf": ("right", "front"),
    "rhf": ("right", "front"),
    "rfr": ("right", "front"),
    "lr": ("left", "rear"),
    "lhr": ("left", "rear"),
    "lrr": ("left", "rear"),
    "rr": ("rear", ""),  # handled carefully below
    "rhr": ("right", "rear"),
    "rrr": ("right", "rear"),
}

_PART_CANONICAL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("floor_pan", ("trunk floor pan", "trunk floor", "floor pan", "floorplan", "floor plan")),
    ("quarter_panel", ("quarter panel", "quarter", "qtr panel", "qtr")),
    ("fender", ("fender", "fnd", "fndr")),
    ("bumper", ("bumper", "bmpr", "bpr", "fascia")),
    ("door", ("door", "dr", "drs", "doors")),
    ("hood", ("hood", "bonnet")),
    (
        "tailgate_decklid",
        (
            "tailgate",
            "deck lid",
            "decklid",
            "trunk lid",
            "trunk",
            "hatch",
            "hatchback",
            "liftgate",
        ),
    ),
    ("pickup_cargo_box", ("cargo box", "pickup box", "truck bed", "bed")),
    ("engine", ("engine", "eng", "long block", "short block")),
    ("transmission", ("transmission", "trans", "tranny", "gearbox")),
    ("frame", ("frame", "subframe", "rail", "cradle")),
    ("cab", ("truck cab", "cab")),
    ("body", ("vehicle body", "body shell", "unibody")),
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "assembly",
        "assy",
        "asm",
        "cover",
        "panel",
        "complete",
        "shell",
        "used",
        "new",
        "oem",
        "aftermarket",
        "lkq",
        "the",
        "and",
        "with",
        "for",
        "side",
        "replaced",
        "replace",
        "repaired",
        "repair",
    }
)


class NormalizedPartSignature(BaseModel):
    """Canonical automotive signature extracted from a mechanic or receipt part label."""

    raw: str
    part_type: str = ""
    side: str = ""  # "left" | "right" | ""
    position: str = ""  # "front" | "rear" | ""
    tokens: list[str] = Field(default_factory=list)


class ReconciliationRow(BaseModel):
    """One aligned row in Jeff's side-by-side TR-13A <-> Receipts comparison."""

    row_key: str
    source: Literal["part3_table", "part2_narrative"]
    tr13a_label: str
    tr13a_detail: str = ""
    status: Literal["matched", "missing_receipt", "verified_manually"]
    matched_receipt: ReceiptPartItem | None = None
    match_score: float = 0.0


class ReceiptReconciliation(BaseModel):
    """Complete side-by-side reconciliation summary for Stage A Receipts Check."""

    rows: list[ReconciliationRow] = Field(default_factory=list)
    extra_receipt_items: list[ReceiptPartItem] = Field(default_factory=list)
    matched_count: int = 0
    missing_count: int = 0
    verified_manually_count: int = 0
    extra_count: int = 0
    no_repairs_title_expected: bool = False


def normalize_part_label(raw: str) -> NormalizedPartSignature:
    """Normalize mechanic or salvage-yard shorthand into canonical (part_type, side, position)."""
    cleaned = re.sub(r"[^A-Za-z0-9\s/&-]", " ", (raw or "").lower())
    cleaned = re.sub(r"[/&-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return NormalizedPartSignature(raw=raw or "")

    part_type = ""
    for canonical, aliases in _PART_CANONICAL_PATTERNS:
        for alias in aliases:
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", cleaned):
                part_type = canonical
                break
        if part_type:
            break

    side = ""
    position = ""
    raw_tokens = cleaned.split()
    kept_tokens: list[str] = []

    for tok in raw_tokens:
        if tok in {"lf", "lhf", "lfr", "rf", "rhf", "rfr", "lr", "lhr", "lrr", "rhr", "rrr"}:
            s, p = _COMBINED_SHORTHAND[tok]
            side = side or s
            position = position or p
            continue
        if tok == "rr":
            # 'rr' means right-rear on doors/quarters/fenders when no side set, or rear on bumpers
            if part_type != "bumper" and not side:
                side = "right"
            position = position or "rear"
            continue
        if tok in _SIDE_SYNONYMS and not side:
            side = _SIDE_SYNONYMS[tok]
            continue
        if tok in _POS_SYNONYMS and not position:
            position = _POS_SYNONYMS[tok]
            continue
        if tok not in _STOPWORDS and len(tok) > 1:
            kept_tokens.append(tok)

    return NormalizedPartSignature(
        raw=raw or "",
        part_type=part_type,
        side=side,
        position=position,
        tokens=kept_tokens,
    )


def score_part_match(expected: NormalizedPartSignature, receipt: NormalizedPartSignature) -> float:
    """Score similarity (0.0 .. 1.0) between a TR-13A expected part and a receipt item."""
    if expected.part_type and receipt.part_type:
        if expected.part_type != receipt.part_type:
            return 0.0
        # Same major component part! Check side & front/rear compatibility
        if expected.side and receipt.side and expected.side != receipt.side:
            return 0.0
        if expected.position and receipt.position and expected.position != receipt.position:
            return 0.0
        score = 0.72
        if expected.side and receipt.side:
            score += 0.14
        elif not expected.side and not receipt.side:
            score += 0.10
        if expected.position and receipt.position:
            score += 0.14
        elif not expected.position and not receipt.position:
            score += 0.10
        return min(1.0, score)

    # Fallback token overlap for non-standard parts (e.g. "radiator support", "headlight")
    exp_set = set(expected.tokens)
    rec_set = set(receipt.tokens)
    if not exp_set or not rec_set:
        return 0.0
    overlap = exp_set & rec_set
    if not overlap:
        return 0.0
    if expected.side and receipt.side and expected.side != receipt.side:
        return 0.0
    if expected.position and receipt.position and expected.position != receipt.position:
        return 0.0
    return len(overlap) / max(len(exp_set), len(rec_set))


def extract_part2_major_mentions(narrative: str) -> list[str]:
    """Extract major component part phrases mentioned in TR-13A Part 2 narrative."""
    if not (narrative or "").strip():
        return []
    # Split clauses on commas, semicolons, periods, newlines, 'and', and slashes
    # while keeping compact shorthand like L/F or R/R intact.
    protected = re.sub(r"\b([lLrR])/([fFrR])\b", r"\1\2", narrative)
    chunks = re.split(r"[,;./\n]+|\band\b", protected, flags=re.IGNORECASE)
    found: list[str] = []
    seen_sigs: set[tuple[str, str, str]] = set()
    for chunk in chunks:
        text = chunk.strip(" .:-")
        if not text:
            continue
        sig = normalize_part_label(text)
        if not sig.part_type:
            continue
        key = (sig.part_type, sig.side, sig.position)
        if key in seen_sigs:
            continue
        seen_sigs.add(key)
        # Format clean readable label
        label_parts = []
        if sig.side:
            label_parts.append(sig.side.title())
        if sig.position:
            label_parts.append(sig.position.title())
        label_parts.append(sig.part_type.replace("_", " ").title())
        found.append(" ".join(label_parts))
    return found


def reconcile_stage_a_receipts(stage_a: StageAData) -> ReceiptReconciliation:
    """Reconcile TR-13A documented repairs/parts against attached receipt parts."""
    expected_entries: list[tuple[str, Literal["part3_table", "part2_narrative"], str, str]] = []
    seen_sigs: set[tuple[str, str, str]] = set()

    for idx, row in enumerate(stage_a.tr13a_major_parts):
        if not isinstance(row, MajorComponentPartRow) or not row.part_name.strip():
            continue
        sig = normalize_part_label(row.part_name)
        if sig.part_type:
            seen_sigs.add((sig.part_type, sig.side, sig.position))
        detail_bits = [b for b in (row.year, row.make, row.vin_or_id) if b]
        expected_entries.append(
            (
                f"p3_{idx}_{row.part_name.strip().lower()}",
                "part3_table",
                row.part_name.strip(),
                " ".join(detail_bits),
            )
        )

    # Also pull major components mentioned in Part 2 narrative if not already covered by Part 3
    # (including when Part 3 specifies a more specific side/position for the same part_type).
    p3_types = {pt for pt, _s, _p in seen_sigs}
    for idx, mention in enumerate(extract_part2_major_mentions(stage_a.tr13a_repairs_explanation)):
        sig = normalize_part_label(mention)
        key_sig = (sig.part_type, sig.side, sig.position)
        if key_sig in seen_sigs:
            continue
        if (not sig.side and not sig.position) and sig.part_type in p3_types:
            continue
        seen_sigs.add(key_sig)
        expected_entries.append(
            (f"p2_{idx}_{mention.lower()}", "part2_narrative", mention, "From Part 2 narrative")
        )

    if not expected_entries and not stage_a.receipt_parts:
        return ReceiptReconciliation(
            no_repairs_title_expected=not bool(stage_a.tr13a_repairs_explanation.strip())
        )

    expected_sigs = [normalize_part_label(label) for _rk, _src, label, _dt in expected_entries]
    receipt_sigs = [normalize_part_label(item.part_name) for item in stage_a.receipt_parts]

    # Global highest-score assignment so an ambiguous early row never steals a better match later
    candidate_pairs: list[tuple[float, int, int]] = []
    for e_idx, exp_sig in enumerate(expected_sigs):
        for r_idx, r_sig in enumerate(receipt_sigs):
            sc = score_part_match(exp_sig, r_sig)
            if sc >= 0.5:
                candidate_pairs.append((sc, e_idx, r_idx))
    candidate_pairs.sort(key=lambda t: (-t[0], t[1], t[2]))

    matched_for_expected: dict[int, tuple[int, float]] = {}
    used_receipt_indices: set[int] = set()
    for sc, e_idx, r_idx in candidate_pairs:
        if e_idx in matched_for_expected or r_idx in used_receipt_indices:
            continue
        matched_for_expected[e_idx] = (r_idx, sc)
        used_receipt_indices.add(r_idx)

    verified_set = set(stage_a.verified_part_keys)
    rows: list[ReconciliationRow] = []
    for e_idx, (row_key, source, label, detail) in enumerate(expected_entries):
        match_info = matched_for_expected.get(e_idx)
        if match_info is not None:
            r_idx, best_score = match_info
            rows.append(
                ReconciliationRow(
                    row_key=row_key,
                    source=source,
                    tr13a_label=label,
                    tr13a_detail=detail,
                    status="matched",
                    matched_receipt=stage_a.receipt_parts[r_idx],
                    match_score=round(best_score, 2),
                )
            )
        else:
            rows.append(
                ReconciliationRow(
                    row_key=row_key,
                    source=source,
                    tr13a_label=label,
                    tr13a_detail=detail,
                    status="verified_manually" if row_key in verified_set else "missing_receipt",
                )
            )

    extra_items = [
        item for idx, item in enumerate(stage_a.receipt_parts) if idx not in used_receipt_indices
    ]

    return ReceiptReconciliation(
        rows=rows,
        extra_receipt_items=extra_items,
        matched_count=sum(1 for r in rows if r.status == "matched"),
        missing_count=sum(1 for r in rows if r.status == "missing_receipt"),
        verified_manually_count=sum(1 for r in rows if r.status == "verified_manually"),
        extra_count=len(extra_items),
        no_repairs_title_expected=False,
    )
