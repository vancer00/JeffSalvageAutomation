"""Safe US handwritten date parser and configurable portal date formatter (Issue #4)."""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel

DateFormat = Literal["DD-MM-YYYY", "MM/DD/YYYY", "MM-DD-YYYY", "YYYY-MM-DD"]
DEFAULT_PORTAL_DATE_FORMAT: DateFormat = "DD-MM-YYYY"

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_ISO_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_STRICT_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_US_NUM_RE = re.compile(r"^(\d{1,2})\s*[-/.\s]\s*(\d{1,2})\s*[-/.\s]\s*(\d{2}|\d{4})$")
_NO_YEAR_RE = re.compile(r"^(\d{1,2})\s*[-/.]\s*(\d{1,2})$")
_MONTH_DAY_YEAR_RE = re.compile(
    r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,|\s)+(\d{2}|\d{4})$"
)
_DAY_MONTH_YEAR_RE = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]+)\.?(?:,|\s)+(\d{2}|\d{4})$"
)
_MONTH_DAY_ONLY_RE = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?$")


class ParsedDate(BaseModel):
    """Result of parsing a raw handwritten or printed US date."""

    raw: str
    valid: bool = False
    iso_date: str = ""
    display_label: str = ""
    ambiguous_day_month: bool = False
    error: str = ""


def _expand_two_digit_year(year_str: str, pivot: int = 50) -> int:
    year = int(year_str)
    if len(year_str) == 2:
        return 2000 + year if year <= pivot else 1900 + year
    return year


def _build_valid_result(raw: str, year: int, month: int, day: int, numeric_us: bool) -> ParsedDate:
    if not (1900 <= year <= 2100):
        return ParsedDate(raw=raw, valid=False, error=f"Year out of valid range: {year}")
    if not (1 <= month <= 12):
        return ParsedDate(raw=raw, valid=False, error=f"Invalid month: {month}")
    max_day = calendar.monthrange(year, month)[1]
    if not (1 <= day <= max_day):
        return ParsedDate(
            raw=raw,
            valid=False,
            error=f"Impossible calendar date: {month:02d}/{day:02d}/{year}",
        )
    parsed = date(year, month, day)
    month_abbr = calendar.month_abbr[month]
    return ParsedDate(
        raw=raw,
        valid=True,
        iso_date=parsed.isoformat(),
        display_label=f"{month_abbr} {day}, {year}",
        ambiguous_day_month=bool(numeric_us and month <= 12 and day <= 12 and month != day),
    )


def parse_us_date(raw: str) -> ParsedDate:
    """Parse US handwritten or printed date strings into canonical YYYY-MM-DD."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return ParsedDate(raw=raw or "", valid=False, error="Empty date")

    # 1. Canonical ISO YYYY-MM-DD (or YYYY/MM/DD)
    match = _ISO_RE.match(cleaned)
    if match:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        return _build_valid_result(raw, year, month, day, numeric_us=False)

    # 2. Written month first: "Dec 10, 2026" or "December 10 26"
    match = _MONTH_DAY_YEAR_RE.match(cleaned)
    if match:
        month = _MONTH_NAMES.get(match.group(1).lower())
        if month is None:
            return ParsedDate(raw=raw, valid=False, error=f"Unknown month name: {match.group(1)}")
        day = int(match.group(2))
        year = _expand_two_digit_year(match.group(3))
        return _build_valid_result(raw, year, month, day, numeric_us=False)

    # 3. Day first with written month: "10 Dec 2026"
    match = _DAY_MONTH_YEAR_RE.match(cleaned)
    if match:
        month = _MONTH_NAMES.get(match.group(2).lower())
        if month is None:
            return ParsedDate(raw=raw, valid=False, error=f"Unknown month name: {match.group(2)}")
        day = int(match.group(1))
        year = _expand_two_digit_year(match.group(3))
        return _build_valid_result(raw, year, month, day, numeric_us=False)

    # 4. Numeric US Month/Day/Year: "12/10/26", "12-10-2026", "12.10.26", "1/5/2026"
    match = _US_NUM_RE.match(cleaned)
    if match:
        month = int(match.group(1))
        day = int(match.group(2))
        year = _expand_two_digit_year(match.group(3))
        return _build_valid_result(raw, year, month, day, numeric_us=True)

    # 5. Missing year detection
    if _NO_YEAR_RE.match(cleaned) or _MONTH_DAY_ONLY_RE.match(cleaned):
        return ParsedDate(raw=raw, valid=False, error="Missing year in date")

    return ParsedDate(raw=raw, valid=False, error=f"Unrecognized date format: {cleaned}")


def format_portal_date(
    iso_date: str,
    fmt: DateFormat = DEFAULT_PORTAL_DATE_FORMAT,
) -> str:
    """Format canonical YYYY-MM-DD (or parseable US date) for a specific portal field."""
    cleaned = (iso_date or "").strip()
    if not cleaned:
        return ""
    if not _STRICT_ISO_RE.match(cleaned):
        parsed = parse_us_date(cleaned)
        if not parsed.valid:
            raise ValueError(f"Cannot format invalid date '{iso_date}': {parsed.error}")
        cleaned = parsed.iso_date

    dt = date.fromisoformat(cleaned)
    if fmt == "DD-MM-YYYY":
        return dt.strftime("%d-%m-%Y")
    if fmt == "MM/DD/YYYY":
        return dt.strftime("%m/%d/%Y")
    if fmt == "MM-DD-YYYY":
        return dt.strftime("%m-%d-%Y")
    if fmt == "YYYY-MM-DD":
        return dt.isoformat()
    raise ValueError(f"Unsupported date format: {fmt}")
