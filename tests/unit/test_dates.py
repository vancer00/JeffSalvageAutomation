"""Unit tests for US handwritten date parser & configurable portal formatter (Issue #4)."""

from __future__ import annotations

import pytest

from shared.dates import format_portal_date, parse_us_date


def test_parse_us_handwritten_variants() -> None:
    cases = [
        ("12/10/26", "2026-12-10", "Dec 10, 2026", True),
        ("12-10-2026", "2026-12-10", "Dec 10, 2026", True),
        ("12.10.26", "2026-12-10", "Dec 10, 2026", True),
        ("1/5/26", "2026-01-05", "Jan 5, 2026", True),
        ("12/25/2026", "2026-12-25", "Dec 25, 2026", False),
        ("Dec 10, 2026", "2026-12-10", "Dec 10, 2026", False),
        ("10 Dec 2026", "2026-12-10", "Dec 10, 2026", False),
        ("2026-12-10", "2026-12-10", "Dec 10, 2026", False),
    ]
    for raw, exp_iso, exp_label, exp_ambig in cases:
        parsed = parse_us_date(raw)
        assert parsed.valid is True, f"Failed on {raw}: {parsed.error}"
        assert parsed.iso_date == exp_iso
        assert parsed.display_label == exp_label
        assert parsed.ambiguous_day_month is exp_ambig


def test_invalid_and_missing_year_dates_flagged() -> None:
    for bad in ("02/30/2026", "15/40/26", "12/10", "Dec 10", "", "not-a-date"):
        parsed = parse_us_date(bad)
        assert parsed.valid is False
        assert parsed.error != ""


def test_format_portal_date_all_four_formats() -> None:
    assert format_portal_date("2026-12-10") == "10-12-2026"  # Default DD-MM-YYYY
    assert format_portal_date("2026-12-10", "DD-MM-YYYY") == "10-12-2026"
    assert format_portal_date("2026-12-10", "MM/DD/YYYY") == "12/10/2026"
    assert format_portal_date("2026-12-10", "MM-DD-YYYY") == "12-10-2026"
    assert format_portal_date("2026-12-10", "YYYY-MM-DD") == "2026-12-10"
    assert format_portal_date("12/10/26", "DD-MM-YYYY") == "10-12-2026"
    assert format_portal_date("2026/12/10", "MM/DD/YYYY") == "12/10/2026"
    assert format_portal_date("2026-1-5", "YYYY-MM-DD") == "2026-01-05"
    assert parse_us_date("Dec. 10th, 2026").iso_date == "2026-12-10"
    assert parse_us_date("10th of Dec 2026").iso_date == "2026-12-10"
    assert parse_us_date("12 / 10 / 2026").iso_date == "2026-12-10"

    with pytest.raises(ValueError):
        format_portal_date("02/30/2026", "DD-MM-YYYY")
