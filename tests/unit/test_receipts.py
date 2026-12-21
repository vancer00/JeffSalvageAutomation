"""Unit tests for offline automotive part synonym matcher & receipt reconciliation (Issue #22)."""

from __future__ import annotations

from shared.receipts import normalize_part_label, reconcile_stage_a_receipts
from shared.schemas import MajorComponentPartRow, ReceiptPartItem, StageAData


def test_automotive_shorthand_normalization_and_matching() -> None:
    sig_tr = normalize_part_label("Left Front Fender")
    sig_rc = normalize_part_label("LH Frt Fender Assembly")
    assert sig_tr.part_type == "fender"
    assert sig_tr.side == "left"
    assert sig_tr.position == "front"
    assert (sig_rc.part_type, sig_rc.side, sig_rc.position) == ("fender", "left", "front")

    stage_a = StageAData(
        tr13a_major_parts=[
            MajorComponentPartRow(part_name="Left Front Fender", year="2020", make="Honda"),
            MajorComponentPartRow(part_name="Front Bumper"),
            MajorComponentPartRow(part_name="Hood"),
            MajorComponentPartRow(part_name="Right Front Door"),
        ],
        receipt_parts=[
            ReceiptPartItem(
                part_name="LH Frt Fnd Assy",
                seller="LKQ",
                invoice_or_donor_vin="INV-101",
                source_document_id="doc-r1",
            ),
            ReceiptPartItem(
                part_name="Frt Bmpr Cover OEM",
                seller="LKQ",
                source_document_id="doc-r1",
            ),
            ReceiptPartItem(
                part_name="Left Front Door Shell",  # Wrong side vs Right Front Door!
                seller="Ace Salvage",
                source_document_id="doc-r2",
            ),
            ReceiptPartItem(
                part_name="Headlight Bracket",
                seller="AutoZone",
                source_document_id="doc-r2",
            ),
        ],
    )

    rec = reconcile_stage_a_receipts(stage_a)
    assert rec.no_repairs_title_expected is False
    assert rec.matched_count == 2  # Left Front Fender + Front Bumper
    assert rec.missing_count == 2  # Hood + Right Front Door (wrong side not matched!)
    assert rec.extra_count == 2  # Left Front Door Shell + Headlight Bracket

    by_label = {r.tr13a_label: r for r in rec.rows}
    assert by_label["Left Front Fender"].status == "matched"
    assert by_label["Left Front Fender"].matched_receipt is not None
    assert by_label["Left Front Fender"].matched_receipt.source_document_id == "doc-r1"
    assert by_label["Hood"].status == "missing_receipt"
    assert by_label["Right Front Door"].status == "missing_receipt"

    # Manual verification toggle clears missing status
    stage_a.verified_part_keys = [by_label["Hood"].row_key]
    rec2 = reconcile_stage_a_receipts(stage_a)
    assert rec2.missing_count == 1
    assert rec2.verified_manually_count == 1


def test_part2_narrative_fallback_and_no_repairs_title_notice() -> None:
    stage_a_p2 = StageAData(
        tr13a_repairs_explanation="Replaced decklid and rear bumper",
        receipt_parts=[ReceiptPartItem(part_name="Tailgate / Trunk Lid", seller="LKQ")],
    )
    rec = reconcile_stage_a_receipts(stage_a_p2)
    assert rec.matched_count == 1
    assert rec.missing_count == 1

    stage_a_empty = StageAData()
    rec_empty = reconcile_stage_a_receipts(stage_a_empty)
    assert rec_empty.no_repairs_title_expected is True


def test_wave2a_receipt_edge_cases() -> None:
    # 'RR Door' sets side='right' and position='rear'; 'RR Bumper' stays side=''
    rr_door = normalize_part_label("RR Door")
    assert (rr_door.part_type, rr_door.side, rr_door.position) == ("door", "right", "rear")
    rr_bmp = normalize_part_label("RR Bumper")
    assert (rr_bmp.part_type, rr_bmp.side, rr_bmp.position) == ("bumper", "", "rear")

    # 'trunk floor pan' classifies as floor_pan, NOT tailgate_decklid
    tfp = normalize_part_label("Trunk Floor Pan")
    assert tfp.part_type == "floor_pan"

    # Broad non-major words do not trigger false component matches
    assert normalize_part_label("Blower Motor").part_type == ""
    assert normalize_part_label("Glove Box Latch").part_type == ""

    # Best-score global assignment: generic row 0 must not steal exact match for row 1
    stage_a = StageAData(
        tr13a_major_parts=[
            MajorComponentPartRow(part_name="Door"),
            MajorComponentPartRow(part_name="Left Front Door"),
        ],
        tr13a_repairs_explanation="Replaced door. Also hood/front bumper.",
        receipt_parts=[
            ReceiptPartItem(part_name="LH Front Door", seller="LKQ"),
        ],
    )
    rec = reconcile_stage_a_receipts(stage_a)
    by_label = {r.tr13a_label: r for r in rec.rows}
    assert by_label["Left Front Door"].status == "matched"
    assert by_label["Door"].status == "missing_receipt"
    # Redundant generic Part 2 'Door' should be suppressed when Part 3 already has Left Front Door
    assert not any(r.source == "part2_narrative" and r.tr13a_label == "Door" for r in rec.rows)
    # Period/slash splits should find Hood & Front Bumper
    assert any(r.tr13a_label == "Hood" for r in rec.rows)
    assert any(r.tr13a_label == "Front Bumper" for r in rec.rows)
