"""Unit tests for offline ISO 3779 VIN validation, repair, WMI decode & cross-check (Issue #2)."""

from __future__ import annotations

from shared.vin import (
    compute_check_digit,
    cross_check_tr13a_vins,
    cross_check_tr13b_vins,
    decode_model_year,
    decode_wmi_make,
    normalize_vin,
    validate_vin,
)


def test_valid_iso3779_vins_and_check_digit() -> None:
    # Known valid ISO 3779 VINs (including check digit 'X' for mod 11 == 10)
    valid_vins = [
        ("1HGCM82633A004352", "3", 2003, "Honda"),
        ("1FAFP40481F192837", "8", 2001, "Ford"),
        ("1FAFP404X1F192838", "X", 2001, "Ford"),
    ]
    for vin, expected_cd, expected_yr, expected_mk in valid_vins:
        # Ensure check digit math matches
        assert compute_check_digit(vin) == expected_cd
        res = validate_vin(vin, expected_year=str(expected_yr), expected_make=expected_mk)
        assert res.is_standard_17 is True
        assert res.check_digit_valid is True
        assert res.decoded_year == expected_yr
        assert res.decoded_make == expected_mk
        assert res.warnings == []


def test_illegal_letter_normalization_o_i_q() -> None:
    # Replace 0->O and 1->I in 1HGCM82633A004352
    dirty = "IHGCM-82633A OO4352"
    norm = normalize_vin(dirty)
    assert norm.normalized == "1HGCM82633A004352"
    assert len(norm.substitutions) == 3

    res = validate_vin(dirty)
    assert res.check_digit_valid is True
    assert any("Auto-normalized" in w for w in res.warnings)


def test_handwriting_single_char_repair_ranking() -> None:
    # Real valid VIN: 1HGCM82633A004352
    # Corrupt '8' (pos 6) to 'B' -> classic mechanic handwriting mix-up
    corrupted = "1HGCMB2633A004352"
    res = validate_vin(corrupted, expected_year="2003", expected_make="Honda")
    assert res.check_digit_valid is False
    assert len(res.repair_candidates) >= 1
    assert any(c.vin == "1HGCM82633A004352" for c in res.repair_candidates)
    # The exact B->8 fix should be top-ranked!
    assert res.repair_candidates[0].vin == "1HGCM82633A004352"
    assert res.repair_candidates[0].position == 6


def test_2010_plus_year_decoding_and_wmi_make() -> None:
    # Build a synthetic valid 2020 Ford VIN (pos 7 is alpha 'T', pos 10 is 'L' -> 2020)
    template = "1FA6P8TH0L5100001"
    cd = compute_check_digit(template)
    valid_2020_ford = template[:8] + cd + template[9:]
    assert decode_model_year(valid_2020_ford) == 2020
    assert decode_wmi_make(valid_2020_ford) == "Ford"
    res = validate_vin(valid_2020_ford, expected_year="2020", expected_make="Ford")
    assert res.check_digit_valid is True
    assert res.warnings == []

    # Mismatched year/make triggers clear warnings
    mismatch_res = validate_vin(valid_2020_ford, expected_year="2018", expected_make="Toyota")
    assert any("VIN year (2020)" in w for w in mismatch_res.warnings)
    assert any("VIN make (Ford)" in w for w in mismatch_res.warnings)


def test_pre_1981_short_vin_handled_gracefully() -> None:
    res = validate_vin("6T07C123456")
    assert res.is_standard_17 is False
    assert res.is_pre_1981_or_short is True
    assert res.check_digit_valid is None


def test_tr13a_and_tr13b_multi_vin_cross_checks() -> None:
    vin_ok = "1HGCM82633A004352"
    vin_bad = "1HGCM82633A004359"

    a_match = cross_check_tr13a_vins(vin_ok, vin_ok)
    assert a_match.all_match is True
    assert a_match.mismatches == []

    a_diff = cross_check_tr13a_vins(vin_ok, vin_bad)
    assert a_diff.all_match is False
    assert len(a_diff.mismatches) == 1

    # Trailing derivative frame VIN (last 8 chars) is allowed; mismatched full/partial VIN flags
    b_ok = cross_check_tr13b_vins(
        public_vin=vin_ok,
        unibody_vin=vin_ok,
        frame_vin="3A004352",
        fed_cert_vin=vin_ok,
    )
    assert b_ok.all_match is True

    b_diff = cross_check_tr13b_vins(
        public_vin=vin_ok,
        unibody_vin=vin_bad,
        frame_vin="9Z999999",
    )
    assert b_diff.all_match is False
    assert len(b_diff.mismatches) == 2


def test_wave2a_vin_edge_cases() -> None:
    # Lowercase helper inputs
    assert compute_check_digit("1hgcm82633a004352") == "3"
    assert decode_model_year("1hgcm82633a004352") == 2003
    assert decode_wmi_make("1hgcm82633a004352") == "Honda"

    # Shared Stellantis WMI (2C3 accepts both Chrysler & Dodge)
    tpl_dodge = "2C3CDXBG0LH100001"
    cd = compute_check_digit(tpl_dodge)
    dodge_vin = tpl_dodge[:8] + cd + tpl_dodge[9:]
    res_dodge = validate_vin(dodge_vin, expected_year="20", expected_make="Dodge")
    assert res_dodge.check_digit_valid is True
    assert res_dodge.warnings == []

    # Make alias ('Chevy' -> Chevrolet) + 30-year cycle tolerance
    tpl_chevy = "1G1ZT53806F100001"
    chevy_vin = tpl_chevy[:8] + compute_check_digit(tpl_chevy) + tpl_chevy[9:]
    res_chevy = validate_vin(chevy_vin, expected_year="2006", expected_make="Chevy")
    assert res_chevy.warnings == []

    # Non-VIN sentinel notes ignored & blank public VIN still cross-checks secondaries
    b_sentinels = cross_check_tr13b_vins(
        public_vin="1HGCM82633A004352",
        unibody_vin="UNABLE TO LOCATE",
        frame_vin="MISSING",
        fed_cert_vin="NO LABEL",
    )
    assert b_sentinels.all_match is True
    assert b_sentinels.mismatches == []

    b_blank_pub = cross_check_tr13b_vins(
        public_vin="",
        unibody_vin="1HGCM82633A004352",
        frame_vin="1HGCM82633A004359",
    )
    assert b_blank_pub.all_match is False
    assert len(b_blank_pub.mismatches) == 1

    # TR-13A validates P3 when P1 is blank
    a_p3 = cross_check_tr13a_vins("", "1HGCM82633A004359")
    assert any("check digit" in w.lower() for w in a_p3.metadata_warnings)
