"""Unit tests for combined Owner+DLN splitter, ownership classifier & name/address parsers (#3)."""

from __future__ import annotations

from shared.parsers import (
    classify_ownership,
    format_us_phone,
    parse_address,
    parse_dln_box,
    split_owner_and_dln,
    split_person_name,
)


def test_split_owner_and_michigan_dln_no_leakage() -> None:
    res = split_owner_and_dln("John Michael Smith  S-123-456-789-012")
    assert res.owner_name == "John Michael Smith"
    assert res.has_dln is True
    assert res.dln_state == "MI"
    assert res.dln_number == "S123456789012"

    # Spaced MI DLN with explicit MI prefix
    res2 = split_owner_and_dln("Jane Doe / MI D 987 654 321 098")
    assert res2.owner_name == "Jane Doe"
    assert res2.dln_state == "MI"
    assert res2.dln_number == "D987654321098"
    assert res2.state_inferred is False


def test_business_owner_still_extracts_dln_per_jeff_confirmation() -> None:
    res = split_owner_and_dln("ACME AUTO SALES LLC  M456789012345")
    assert res.owner_name == "ACME AUTO SALES LLC"
    assert res.has_dln is True
    assert res.dln_state == "MI"
    assert res.dln_number == "M456789012345"

    ownership = classify_ownership(res.owner_name)
    assert ownership.ownership_type == "Business"
    assert ownership.confidence >= 0.9


def test_out_of_state_and_none_dln_handling() -> None:
    oh = split_owner_and_dln("Robert Brown, OH AB123456")
    assert oh.owner_name == "Robert Brown"
    assert oh.has_dln is True
    assert oh.dln_state == "OH"
    assert oh.dln_number == "AB123456"

    none_res = split_owner_and_dln("Sarah Connor - NONE")
    assert none_res.owner_name == "Sarah Connor"
    assert none_res.has_dln is False
    assert none_res.dln_number == ""

    # Standalone TR-13B DLN box
    b_box = parse_dln_box("B 111 222 333 444")
    assert b_box.has_dln is True
    assert b_box.dln_state == "MI"
    assert b_box.dln_number == "B111222333444"

    b_out = parse_dln_box("IN 4567-89-0123")
    assert b_out.has_dln is True
    assert b_out.dln_state == "IN"
    assert b_out.dln_number == "4567890123"


def test_ownership_classifier() -> None:
    assert classify_ownership("Midwest Collision & Body Shop").ownership_type == "Business"
    assert classify_ownership("Great Lakes Motors Inc.").ownership_type == "Business"
    assert classify_ownership("Detroit Salvage Rebuilders").ownership_type == "Business"
    assert classify_ownership("Jane Elizabeth Doe").ownership_type == "Individual"
    assert classify_ownership("Carlos Mendez").ownership_type == "Individual"


def test_person_name_splitter() -> None:
    p1 = split_person_name("John Allen Smith Jr.")
    assert p1.first_name == "John"
    assert p1.middle_name == "Allen"
    assert p1.last_name == "Smith Jr."

    p2 = split_person_name("Maria Garcia")
    assert p2.first_name == "Maria"
    assert p2.middle_name == ""
    assert p2.last_name == "Garcia"

    p3 = split_person_name("Doe, Jane Marie")
    assert p3.first_name == "Jane"
    assert p3.middle_name == "Marie"
    assert p3.last_name == "Doe"


def test_address_parser_with_units_and_tr13b_city_zip() -> None:
    a1 = parse_address(
        street_raw="4500 Woodward Ave Apt 4B",
        city_raw="Detroit",
        state_raw="MI",
        zip_raw="48201",
    )
    assert a1.street == "4500 Woodward Ave"
    assert a1.unit_type == "APT"
    assert a1.unit_number == "4B"
    assert a1.city == "Detroit"
    assert a1.state == "MI"
    assert a1.zip_code == "48201"
    assert a1.state_inferred is False

    # TR-13B combined CITY & ZIP with no printed state -> defaults to MI
    b_addr = parse_address(
        street_raw="900 S Cedar St Suite 200",
        city_zip_combined="Lansing 48910",
    )
    assert b_addr.street == "900 S Cedar St"
    assert b_addr.unit_type == "STE"
    assert b_addr.unit_number == "200"
    assert b_addr.city == "Lansing"
    assert b_addr.state == "MI"
    assert b_addr.zip_code == "48910"
    assert b_addr.state_inferred is True


def test_phone_formatter() -> None:
    assert format_us_phone("517-555-0199") == "(517) 555-0199"
    assert format_us_phone("1 (313) 555.8822") == "(313) 555-8822"


def test_normalize_us_state() -> None:
    from shared.parsers import normalize_us_state

    assert normalize_us_state("nj") == "NJ"
    assert normalize_us_state("STATE OF NEW JERSEY MOTOR VEHICLE COMMISSION") == "NJ"
    assert normalize_us_state("Michigan") == "MI"
    assert normalize_us_state("FLHSMV State of Florida") == "FL"
    assert normalize_us_state("Certificate of Title") == ""


def test_mi_dln_ocr_digit_repair_preserves_owner_split() -> None:
    """Verify MI [A-Z]\\d{12} OCR digit slips repair in combined/standalone boxes (#45)."""
    from shared.parsers import repair_mi_dln_token

    assert repair_mi_dln_token("HS36 582 419 204") == "H536582419204"
    assert repair_mi_dln_token("MI H536-582-419-20O") == "H536582419200"
    assert repair_mi_dln_token("NOTADLN12345") is None

    combined = split_owner_and_dln("MARCUS ALLEN HENDERSON  HS36 582 419 204")
    assert combined.owner_name == "MARCUS ALLEN HENDERSON"
    assert combined.has_dln is True
    assert combined.dln_state == "MI"
    assert combined.dln_number == "H536582419204"

    box = parse_dln_box("MIHS36582419204")
    assert box.has_dln is True
    assert box.dln_state == "MI"
    assert box.dln_number == "H536582419204"
    assert box.state_inferred is False


def test_wave2a_parser_edge_cases() -> None:
    # Out-of-state 13-char DLN must NOT be hijacked as MI
    fl = split_owner_and_dln("Elena Cruz FL S123456789012")
    assert fl.has_dln is True
    assert fl.dln_state == "FL"
    assert fl.dln_number == "S123456789012"
    assert fl.owner_name == "Elena Cruz"

    # Labeled DL# with 2-letter prefix must not truncate
    ab = split_owner_and_dln("Sam Lee DL# AB123456")
    assert ab.owner_name == "Sam Lee"
    assert ab.has_dln is True
    assert ab.dln_number == "AB123456"

    # Word 'RAPID' ending in 'PID' must not get chopped
    rap = split_owner_and_dln("RAPID S123456789012")
    assert rap.owner_name == "RAPID"
    assert rap.dln_number == "S123456789012"

    # Bare trailing surname 'NA' must not be treated as N/A
    na_name = split_owner_and_dln("DAVID NA")
    assert na_name.owner_name == "DAVID NA"
    assert na_name.has_dln is False

    # Explicit NO ID / NO PID
    no_id = split_owner_and_dln("Alex Ray - NO PID")
    assert no_id.owner_name == "Alex Ray"
    assert no_id.has_dln is False

    # Name suffix with comma
    jr = split_person_name("John Smith, Jr.")
    assert (jr.first_name, jr.last_name) == ("John", "Smith Jr.")
    jr2 = split_person_name("Smith, John Jr.")
    assert (jr2.first_name, jr2.last_name) == ("John", "Smith Jr.")

    # Surname false positives & co-owners
    assert classify_ownership("John Ford").ownership_type == "Individual"
    assert classify_ownership("Mary Dodge").ownership_type == "Individual"
    assert classify_ownership("John Smith & Jane Doe").ownership_type == "Individual"
    assert classify_ownership("Bill Brown Ford").ownership_type == "Business"

    # Line-2 unit, Apt #4B, extra comma, full state name
    addr = parse_address(
        street_raw="100 Main St\nApt #4B",
        city_zip_combined="Detroit, Michigan, 48201",
    )
    assert addr.street == "100 Main St"
    assert addr.unit_type == "APT"
    assert addr.unit_number == "4B"
    assert addr.city == "Detroit"
    assert addr.state == "MI"
    assert addr.zip_code == "48201"
    assert addr.state_inferred is False

    # normalize_us_state handles punctuation
    from shared.parsers import normalize_us_state

    assert normalize_us_state("Michigan.") == "MI"
    assert normalize_us_state("N.J.") == "NJ"


def test_split_concatenated_location() -> None:
    from shared.parsers import split_concatenated_location

    assert split_concatenated_location("1234 FORD RD DEARBORN MI 48126", "") == (
        "1234 FORD RD",
        "DEARBORN MI 48126",
    )
    assert split_concatenated_location("1234 MAIN ST, DETROIT, MI 48201", "") == (
        "1234 MAIN ST",
        "DETROIT, MI 48201",
    )
    # Already-split and street-only inputs must remain untouched
    assert split_concatenated_location("900 S Cedar St", "Lansing 48910") == (
        "900 S Cedar St",
        "Lansing 48910",
    )
    assert split_concatenated_location("900 S Cedar St", "") == ("900 S Cedar St", "")
