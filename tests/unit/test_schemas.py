"""Unit tests for canonical Stage A, Stage B, Officer Profile, and Case schemas (Issue #1)."""

from __future__ import annotations

import pytest

from shared.schemas import (
    FEDERAL_THEFT_PARTS,
    AddressData,
    InspectionCase,
    MajorComponentPartRow,
    MechanicCertification,
    OfficerProfile,
    PartsLabelingItem,
    ReceiptPartItem,
    StageAData,
    StageBData,
)


def test_stage_a_defaults_dual_mechanics_and_portal_projection() -> None:
    profile = OfficerProfile(
        agency="Lansing PD",
        rank="Officer",
        badge_number="412",
    )
    stage_a = StageAData(
        owner_name="Acme Auto Sales LLC",
        owner_phone="5175551234",
        ownership_type="Business",
        owner_address=AddressData(street="123 Main St", city="Lansing", zip_code="48911"),
        vin="1FA6P8TH5L5100001",
        mechanic_page3_vin="1FA6P8TH5L5100001",
        title_number="MI-99887766",
        mechanics=[
            MechanicCertification(printed_name="Jane Wrench", certificate_number="M-1001"),
            MechanicCertification(printed_name="Bob Tech", certificate_number="M-2002"),
        ],
        has_dln=True,
        dln_state="MI",
        applicant_dln="S123456789012",
        tr13a_repairs_explanation="Replaced front bumper and hood",
        tr13a_major_parts=[MajorComponentPartRow(part_name="Front Bumper", year="2020")],
        receipt_parts=[ReceiptPartItem(part_name="Front Bumper Assembly", seller="LKQ")],
    )

    assert stage_a.owner_phone == "(517) 555-1234"
    assert stage_a.title_state == "MI"
    assert stage_a.title_state_inferred is True
    assert stage_a.mechanic_number == "M-1001"
    assert stage_a.mi_dln == "S123456789012"
    assert stage_a.vin_cross_check_match is True

    pages = stage_a.to_portal_pages(profile)
    assert pages["A1"]["ownership_type"] == "Business"
    assert pages["A1"]["owner_phone"] == "(517) 555-1234"
    # Police complaint number is per-case only (#39) -> blank when not extracted
    assert pages["A2"]["police_complaint_number"] == ""
    assert pages["A3"]["state"] == "MI"
    assert pages["A4"]["mechanic_number"] == "M-1001"
    assert pages["A4"]["has_dln"] is True
    assert pages["A4"]["mi_dln"] == "S123456789012"

    # Per-case complaint number projects directly to A2 (#39)
    stage_a.police_complaint_number = "CMP-SHARPIE-99"
    assert stage_a.to_portal_pages(profile)["A2"]["police_complaint_number"] == "CMP-SHARPIE-99"


def test_stage_a_individual_owner_splits_first_middle_last() -> None:
    profile = OfficerProfile(agency="Lansing PD", rank="Officer")
    ind = StageAData(owner_name="John Allen Smith Jr.", ownership_type="Individual")
    assert ind.owner_first_name == "John"
    assert ind.owner_middle_name == "Allen"
    assert ind.owner_last_name == "Smith Jr."
    a1 = ind.to_portal_pages(profile)["A1"]
    assert a1["ownership_type"] == "Individual"
    assert a1["owner_first_name"] == "John"
    assert a1["owner_middle_name"] == "Allen"
    assert a1["owner_last_name"] == "Smith Jr."


def test_stage_b_inverted_public_vin_checkbox_logic() -> None:
    # Paper checkbox UNCHECKED -> Portal Has Public VIN Plate = Yes
    b_present = StageBData(public_vin_plate_missing_checked=False, public_vin="1HGCM82633A004352")
    assert b_present.has_public_vin_plate is True
    assert b_present.public_vin_plate_missing_checked is False

    # Paper checkbox CHECKED -> Portal Has Public VIN Plate = No
    b_missing = StageBData(
        public_vin_plate_missing_checked=True,
        missing_vin_plate_reason="Dash replaced in collision",
    )
    assert b_missing.has_public_vin_plate is False
    assert b_missing.public_vin_plate_missing_checked is True

    # Reverse direction: setting portal flag syncs paper checkbox flag
    b_portal = StageBData(has_public_vin_plate=False)
    assert b_portal.public_vin_plate_missing_checked is True

    # Contradictory explicit flags raise ValueError
    with pytest.raises(ValueError, match="Contradictory Public VIN plate flags"):
        StageBData(public_vin_plate_missing_checked=True, has_public_vin_plate=True)


def test_stage_b_14_federal_theft_parts_and_date_projection() -> None:
    profile = OfficerProfile(badge_number="412", svi_number="SVI-77")
    stage_b = StageBData(
        control_number="540888",
        records_inspection_duration_min=15,
        records_inspection_date="2026-12-10",
        physical_inspection_duration_min=30,
        physical_inspection_date="2026-12-11",
        inspection_fee="100.00",
        lein_ncic_check_date="2026-12-10",
        applicant_first_name="John",
        applicant_last_name="Doe",
        has_dln=True,
        dln_state="MI",
        dln_number="D123456789012",
        requires_parts_labeling=True,
        parts_labeling_items=[
            PartsLabelingItem(
                key="left_front_fender",
                label="Left Front Fender",
                observed_number="1HGCM82633A004352",
            ),
            PartsLabelingItem(key="hood", label="Hood", observed_number="R-DOT-991"),
        ],
        comments="All major parts inspected.",
    )

    assert len(stage_b.parts_labeling_items) == 14
    assert [p.key for p in stage_b.parts_labeling_items] == [k for k, _ in FEDERAL_THEFT_PARTS]
    assert stage_b.inspection_address.state == "MI"

    # Default portal date format is DD-MM-YYYY, with per-field overrides supported
    pages = stage_b.to_portal_pages(profile, date_formats={"lein_ncic_check_date": "MM/DD/YYYY"})
    assert pages["B1"]["control_number"] == "540888"
    assert pages["B2"]["records_inspection_date"] == "10-12-2026"
    assert pages["B2"]["physical_inspection_date"] == "11-12-2026"
    assert pages["B2"]["lein_ncic_check_date"] == "12/10/2026"
    assert pages["B3"]["state"] == "MI"
    assert pages["B5"]["has_public_vin_plate"] is True
    assert pages["B6"]["requires_parts_labeling"] is True
    assert pages["B6"]["part_left_front_fender"] == "1HGCM82633A004352"
    assert pages["B6"]["part_hood"] == "R-DOT-991"
    assert pages["B6"]["part_pickup_cargo_box"] == ""
    assert pages["B7"]["officer_badge_number"] == "412"


def test_inspection_case_json_roundtrip() -> None:
    profile = OfficerProfile(agency="Detroit PD", rank="Sgt", badge_number="909")
    case = InspectionCase(
        case_id="case-001",
        stage="stage_b",
        stage_b=StageBData(control_number="540888", public_vin_plate_missing_checked=True),
    )
    raw_json = case.model_dump_json()
    restored = InspectionCase.model_validate_json(raw_json)
    assert restored.case_id == "case-001"
    assert restored.stage_b is not None
    assert restored.stage_b.has_public_vin_plate is False
    payload = restored.build_portal_payload(profile)
    assert payload["B1"]["control_number"] == "540888"
    assert payload["B5"]["has_public_vin_plate"] is False
    assert payload["B7"]["officer_badge_number"] == "909"


def test_wave3a_dln_sync_whitespace_state_and_stage_b_name_split() -> None:
    # Whitespace-only state normalizes to MI
    addr = AddressData(street="123 Main", state="   ")
    assert addr.state == "MI"

    # Non-MI or has_dln=False clears mi_dln even if stale mi_dln supplied
    a_oh = StageAData(has_dln=True, dln_state="OH", applicant_dln="AB123456", mi_dln="OLDMI")
    assert a_oh.mi_dln == ""
    a_no = StageAData(has_dln=False, dln_state="MI", applicant_dln="S123456789012")
    assert a_no.mi_dln == ""
    assert a_no.to_portal_pages(OfficerProfile())["A4"]["mi_dln"] == ""

    # Explicit empty mechanic_number is NOT overwritten by mechanics[0]
    a_mech = StageAData(
        mechanics=[MechanicCertification(printed_name="Jane", certificate_number="M-1")],
        mechanic_number="",
    )
    assert a_mech.mechanic_number == ""

    # Stage B splits applicant_full_name when first/last absent & normalizes part_ keys
    sb = StageBData(
        applicant_full_name="Jane Marie Doe",
        dln_state="   ",
        parts_labeling_items=[
            PartsLabelingItem(key="part_hood", label="Hood", observed_number="H-1")
        ],
    )
    assert sb.dln_state == "MI"
    assert (sb.applicant_first_name, sb.applicant_middle_name, sb.applicant_last_name) == (
        "Jane",
        "Marie",
        "Doe",
    )
    assert {p.key: p.observed_number for p in sb.parts_labeling_items}["hood"] == "H-1"
