"""Combined Owner+DLN splitter, ownership classifier, and name/address parsers (Issue #3)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

OwnershipType = Literal["Individual", "Business"]

US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL",
        "AK",
        "AZ",
        "AR",
        "CA",
        "CO",
        "CT",
        "DE",
        "DC",
        "FL",
        "GA",
        "HI",
        "ID",
        "IL",
        "IN",
        "IA",
        "KS",
        "KY",
        "LA",
        "ME",
        "MD",
        "MA",
        "MI",
        "MN",
        "MS",
        "MO",
        "MT",
        "NE",
        "NV",
        "NH",
        "NJ",
        "NM",
        "NY",
        "NC",
        "ND",
        "OH",
        "OK",
        "OR",
        "PA",
        "RI",
        "SC",
        "SD",
        "TN",
        "TX",
        "UT",
        "VT",
        "VA",
        "WA",
        "WV",
        "WI",
        "WY",
        "ON",
        "QC",
    }
)

US_STATE_NAME_TO_CODE: dict[str, str] = {
    "ALABAMA": "AL",
    "ALASKA": "AK",
    "ARIZONA": "AZ",
    "ARKANSAS": "AR",
    "CALIFORNIA": "CA",
    "COLORADO": "CO",
    "CONNECTICUT": "CT",
    "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL",
    "FLHSMV": "FL",
    "GEORGIA": "GA",
    "HAWAII": "HI",
    "IDAHO": "ID",
    "ILLINOIS": "IL",
    "INDIANA": "IN",
    "IOWA": "IA",
    "KANSAS": "KS",
    "KENTUCKY": "KY",
    "LOUISIANA": "LA",
    "MAINE": "ME",
    "MARYLAND": "MD",
    "MASSACHUSETTS": "MA",
    "MICHIGAN": "MI",
    "MINNESOTA": "MN",
    "MISSISSIPPI": "MS",
    "MISSOURI": "MO",
    "MONTANA": "MT",
    "NEBRASKA": "NE",
    "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ",
    "NJ MVC": "NJ",
    "NEW MEXICO": "NM",
    "NEW YORK": "NY",
    "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND",
    "OHIO": "OH",
    "OHIO BMV": "OH",
    "OKLAHOMA": "OK",
    "OREGON": "OR",
    "PENNSYLVANIA": "PA",
    "PENNDOT": "PA",
    "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN",
    "TEXAS": "TX",
    "TXDMV": "TX",
    "UTAH": "UT",
    "VERMONT": "VT",
    "VIRGINIA": "VA",
    "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI",
    "WYOMING": "WY",
    "ONTARIO": "ON",
    "QUEBEC": "QC",
    "MI SOS": "MI",
    "IND BMV": "IN",
    "IN BMV": "IN",
    "IL SOS": "IL",
    "NYSDMV": "NY",
    "NCDMV": "NC",
}

_STATE_NAMES_BY_LENGTH: tuple[tuple[str, str], ...] = tuple(
    sorted(US_STATE_NAME_TO_CODE.items(), key=lambda kv: len(kv[0]), reverse=True)
)


def normalize_us_state(raw: str) -> str:
    """Normalize a 2-letter code, full US state name, or DMV/MVC header into a 2-letter code."""
    cleaned = re.sub(r"[^A-Z0-9\s]", "", (raw or "").upper())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    if cleaned in US_STATE_CODES:
        return cleaned
    for name, code in _STATE_NAMES_BY_LENGTH:
        if re.search(rf"\b{re.escape(name)}\b", cleaned):
            return code
    return ""

# Michigan DLN/PID: 1 letter followed by 12 digits, optionally grouped with spaces/hyphens
_MI_DLN_RE = re.compile(
    r"(?i)(?:^|[\s,;/-])(?:(?:\b(?:MI|MICHIGAN)\s+)?(?:\b(?:DLN?|DL\s*#|ID\s*#|PID\s*#?)\s*[:#-]?\s*)?)"
    r"([A-Z][\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3})\b"
)

_MI_DLN_OCR_DIGIT_MAP: dict[str, str] = {
    "S": "5",
    "O": "0",
    "Q": "0",
    "D": "0",
    "I": "1",
    "L": "1",
    "Z": "2",
    "B": "8",
    "G": "6",
}

# OCR-tolerant Michigan DLN/PID (accepts common digit-as-letter slips in positions 2-13)
_MI_DLN_FUZZY_RE = re.compile(
    r"(?i)(?:^|[\s,;/-])(?:(?:MI|MICHIGAN)\s*)?(?:DLN?|DL\s*#|ID\s*#|PID\s*#?)?[:#\s-]*"
    r"([A-Z][\s-]?[0-9SOQDILZBG]{3}[\s-]?[0-9SOQDILZBG]{3}[\s-]?[0-9SOQDILZBG]{3}[\s-]?[0-9SOQDILZBG]{3})\b"
)

# Explicit DL/ID label or state prefix + alphanumeric license containing >= 5 digits
# Requires a separator between the 2-letter state code and token so "OH123456" isn't split.
_EXPLICIT_STATE_DLN_RE = re.compile(
    r"(?i)(?:[,;/\-|\s]+|^)(?:\b(?:DLN?|DL\s*#|ID\s*#|PID\s*#?)\s*[:#-]?\s*)?"
    r"\b([A-Z]{2})(?:[\s\-:#]+)([A-Z0-9][A-Z0-9 -]{4,20}[A-Z0-9])\b"
)

# Explicit DL#/ID#/PID# label without state prefix
_LABELED_DLN_RE = re.compile(
    r"(?i)(?:[,;/\-|\s]+|^)\b(?:DLN?|DL|DRIVER'?S?\s*LIC(?:ENSE)?|PID|STATE\s*ID)"
    r"(?:\s*(?:#|NO\.?|:)\s*|\s+)"
    r"(?:([A-Z]{2})[\s\-:#]+)?([A-Z0-9][A-Z0-9-]{4,16})\b"
)

# Require an explicit separator or DL/ID/PID label before bare N/A / NONE / NO ID / NO PID
_NONE_DLN_RE = re.compile(
    r"(?i)(?:(?:[,;/\-|:]+\s*|\b(?:DLN?|ID|PID)\s*[:#-]?\s*|\s+\b(?:DLN?|ID|PID)\s+)"
    r"(?:NONE|N/?A|NO\s+(?:DLN?|ID|PID))|\s+(?:NONE|NO\s+(?:DLN?|ID|PID)))$"
)

# Strong legal/business entity suffixes & automotive trade terms
_STRONG_BUSINESS_TERMS: tuple[str, ...] = (
    "LLC",
    "L.L.C.",
    "INC",
    "INC.",
    "INCORPORATED",
    "CORP",
    "CORP.",
    "CORPORATION",
    "LTD",
    "LTD.",
    "LLP",
    "PLLC",
    "DBA",
    "D/B/A",
    "ENTERPRISES",
    "HOLDINGS",
    "GROUP",
    "TRUST",
    "PARTNERS",
    "PROPERTIES",
    "LEASING",
    "RENTALS",
    "DEALERSHIP",
    "SERVICES",
    "SOLUTIONS",
    "INDUSTRIES",
    "LOGISTICS",
    "TRUCKING",
    "COMPANY",
    "CO.",
)

_AUTO_BUSINESS_TERMS: tuple[str, ...] = (
    "AUTO",
    "AUTOS",
    "AUTOMOTIVE",
    "MOTORS",
    "MOTOR",
    "SALES",
    "COLLISION",
    "BODY SHOP",
    "BODYSHOP",
    "SALVAGE",
    "GARAGE",
    "REPAIR",
    "REPAIRS",
    "CUSTOMS",
    "TOWING",
    "PARTS",
    "REBUILDERS",
    "REBUILD",
    "EXPORTS",
    "IMPORTS",
    "WHOLESALE",
    "AUCTION",
    "FLEET",
    "CAR CARE",
    "CHEVROLET",
    "FORD",
    "DODGE",
    "TOYOTA",
    "HONDA",
)

_NAME_SUFFIXES: frozenset[str] = frozenset({"JR", "JR.", "SR", "SR.", "II", "III", "IV", "V"})

_UNIT_RE = re.compile(
    r"(?i)(?:^|,\s*|\s+)(APT|APARTMENT|STE|SUITE|UNIT|LOT|BLDG|BUILDING|FL|FLOOR|RM|ROOM|#)"
    r"(?:\.?\s*#?\s*)([A-Z0-9-]+)$"
)

_CITY_STATE_ZIP_RE = re.compile(
    r"^\s*([^,\d]+?)(?:,\s*|\s+)(?:([A-Za-z][A-Za-z .]{1,20}?)(?:,\s*|\s+))?"
    r"(\d{5}(?:-\d{4})?)\s*$"
)

_STREET_SUFFIX_SPLIT_RE = re.compile(
    r"^(.*?\b(?:RD|ROAD|ST|STREET|AVE|AVENUE|BLVD|BOULEVARD|DR|DRIVE|LN|LANE|"
    r"CT|COURT|WAY|PKWY|PARKWAY|HWY|HIGHWAY|PL|PLACE|CIR|CIRCLE|TRL|TRAIL|"
    r"MILE|MI|SQ|TER|TERRACE)\.?)"
    r"(?:\s*,\s*|\s+)"
    r"([A-Za-z][A-Za-z .'-]+?(?:,?\s+[A-Za-z]{2})?\s+\d{5}(?:-\d{4})?)\s*$",
    re.IGNORECASE,
)


def split_concatenated_location(street: str, city_zip: str) -> tuple[str, str]:
    """Split street + city/state/ZIP if a VLM concatenated both TR-13B boxes into street."""
    st = (street or "").strip()
    cz = (city_zip or "").strip()
    if cz or not st:
        return st, cz
    match = _STREET_SUFFIX_SPLIT_RE.match(st)
    if match:
        return match.group(1).strip().rstrip(","), match.group(2).strip()
    if "," in st:
        head, tail = st.split(",", 1)
        if re.search(r"\b\d{5}(?:-\d{4})?\b", tail):
            return head.strip(), tail.strip()
    return st, cz


class OwnerDlnSplit(BaseModel):
    """Result of splitting TR-13A's combined Owner Name + DLN/PID field."""

    raw: str
    owner_name: str = ""
    has_dln: bool = False
    dln_state: str = ""
    dln_number: str = ""
    state_inferred: bool = False


class OwnershipClassification(BaseModel):
    """Inferred Business vs. Individual classification for Stage A Page 1."""

    owner_name: str
    ownership_type: OwnershipType
    confidence: float
    matched_terms: list[str] = Field(default_factory=list)


class PersonNameParts(BaseModel):
    """Split applicant name for Stage B Page 4."""

    raw: str
    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""


class ParsedAddress(BaseModel):
    """Structured address output for Stage A Page 3 and Stage B Page 3."""

    street: str = ""
    city: str = ""
    state: str = "MI"
    zip_code: str = ""
    unit_type: str = ""
    unit_number: str = ""
    address_line_2: str = ""
    state_inferred: bool = False


def _clean_dln_token(token: str) -> str:
    return re.sub(r"[\s-]", "", token).upper()


def repair_mi_dln_token(raw_token: str) -> str | None:
    """Repair common single-char OCR digit slips inside a 13-char Michigan DLN ([A-Z]\\d{12})."""
    tok = _clean_dln_token(raw_token)
    if len(tok) == 15 and tok.startswith("MI"):
        tok = tok[2:]
    if len(tok) != 13 or not tok[0].isalpha():
        return None
    suffix = tok[1:]
    if suffix.isdigit():
        return tok
    if sum(c.isdigit() for c in suffix) < 9:
        return None
    fixed_chars: list[str] = []
    for ch in suffix:
        if ch.isdigit():
            fixed_chars.append(ch)
        elif ch in _MI_DLN_OCR_DIGIT_MAP:
            fixed_chars.append(_MI_DLN_OCR_DIGIT_MAP[ch])
        else:
            return None
    return f"{tok[0]}{''.join(fixed_chars)}"


def _clean_owner_fragment(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"[\s,;/|:-]+$", "", cleaned)
    cleaned = re.sub(r"^[\s,;/|:-]+", "", cleaned)
    # Strip dangling label words like "DL", "DLN", "ID", "PID"
    cleaned = re.sub(r"(?i)(?:\s+|[-,;/|]+)(?:DLN?|DL\s*#|ID\s*#|PID\s*#?)$", "", cleaned)
    return cleaned.strip(" ,;/|:-")


def parse_dln_box(raw: str, default_state: str = "MI") -> OwnerDlnSplit:
    """Parse a dedicated DLN/PID box (such as TR-13B Row 2)."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return OwnerDlnSplit(raw=raw or "", has_dln=False)

    if re.fullmatch(r"(?i)(?:NONE|N/?A|NO|NO\s+(?:DLN?|ID|PID))", cleaned):
        return OwnerDlnSplit(raw=raw or "", has_dln=False)

    # Check explicit out-of-state 2-letter prefix BEFORE MI default so FL/MD/MN 13-char DLNs
    # aren't hijacked as Michigan licenses.
    state_match = re.match(r"(?i)^([A-Z]{2})[\s\-:#]+([A-Z0-9 -]{4,22})$", cleaned)
    if state_match:
        st = state_match.group(1).upper()
        tok = _clean_dln_token(state_match.group(2))
        if st in US_STATE_CODES and any(c.isdigit() for c in tok):
            return OwnerDlnSplit(
                raw=raw or "",
                has_dln=True,
                dln_state=st,
                dln_number=tok,
                state_inferred=False,
            )

    # Check Michigan 1-letter + 12-digit format (with OCR digit-slip repair)
    mi_match = _MI_DLN_RE.search(cleaned)
    if mi_match:
        return OwnerDlnSplit(
            raw=raw or "",
            has_dln=True,
            dln_state="MI",
            dln_number=_clean_dln_token(mi_match.group(1)),
            state_inferred="MI" not in cleaned.upper(),
        )

    repaired_whole = repair_mi_dln_token(cleaned)
    if repaired_whole:
        return OwnerDlnSplit(
            raw=raw or "",
            has_dln=True,
            dln_state="MI",
            dln_number=repaired_whole,
            state_inferred="MI" not in cleaned.upper(),
        )

    mi_fuzzy = _MI_DLN_FUZZY_RE.search(cleaned)
    if mi_fuzzy:
        repaired_fuzzy = repair_mi_dln_token(mi_fuzzy.group(1))
        if repaired_fuzzy:
            return OwnerDlnSplit(
                raw=raw or "",
                has_dln=True,
                dln_state="MI",
                dln_number=repaired_fuzzy,
                state_inferred="MI" not in cleaned.upper(),
            )

    # Check compact 2-letter state prefix + license token (e.g. "OH123456") only when
    # the suffix is strictly digits/separators or non-MI state prefix
    compact_state = re.match(r"(?i)^([A-Z]{2})([A-Z0-9-]{4,18})$", cleaned)
    if compact_state:
        st = compact_state.group(1).upper()
        tok = _clean_dln_token(compact_state.group(2))
        if st in US_STATE_CODES and any(c.isdigit() for c in tok) and tok[0].isdigit():
            return OwnerDlnSplit(
                raw=raw or "",
                has_dln=True,
                dln_state=st,
                dln_number=tok,
                state_inferred=False,
            )

    # Trailing 2-letter state suffix: "AB123456 OH"
    trail_match = re.match(r"(?i)^([A-Z0-9-]{4,18})\s*\(?([A-Z]{2})\)?$", cleaned)
    if trail_match:
        tok = _clean_dln_token(trail_match.group(1))
        st = trail_match.group(2).upper()
        if st in US_STATE_CODES and any(c.isdigit() for c in tok):
            return OwnerDlnSplit(
                raw=raw or "",
                has_dln=True,
                dln_state=st,
                dln_number=tok,
                state_inferred=False,
            )

    # Bare alphanumeric token with digits -> default to MI (inferred)
    bare = _clean_dln_token(cleaned)
    if len(bare) >= 5 and any(c.isdigit() for c in bare):
        return OwnerDlnSplit(
            raw=raw or "",
            has_dln=True,
            dln_state=default_state,
            dln_number=bare,
            state_inferred=True,
        )

    return OwnerDlnSplit(raw=raw or "", has_dln=False)


def split_owner_and_dln(raw: str) -> OwnerDlnSplit:
    """Split TR-13A's combined 'Owner's name and driver's license number or ID number' box.

    Confirmed rule (Jeff): Even when owner_name classifies as Business, an individual
    representative's DLN or State ID is still submitted and MUST be extracted.
    """
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return OwnerDlnSplit(raw=raw or "")

    # 1. Explicit NONE / N/A / NO ID / NO PID trailing marker
    if re.fullmatch(r"(?i)(?:NONE|N/?A|NO\s+(?:DLN?|ID|PID))", cleaned):
        return OwnerDlnSplit(raw=raw or "", owner_name="", has_dln=False)
    none_match = _NONE_DLN_RE.search(cleaned)
    if none_match:
        owner = _clean_owner_fragment(cleaned[: none_match.start()])
        return OwnerDlnSplit(raw=raw or "", owner_name=owner, has_dln=False)

    # 2. Explicit out-of-state 2-letter prefix + license token BEFORE MI default so FL/MD/MN
    # 13-char licenses aren't hijacked as Michigan.
    for st_match in _EXPLICIT_STATE_DLN_RE.finditer(cleaned):
        st = st_match.group(1).upper()
        tok = _clean_dln_token(st_match.group(2))
        if st in US_STATE_CODES and st != "MI" and sum(c.isdigit() for c in tok) >= 4:
            before = cleaned[: st_match.start()]
            after = cleaned[st_match.end() :]
            owner = _clean_owner_fragment(f"{before} {after}")
            return OwnerDlnSplit(
                raw=raw or "",
                owner_name=owner,
                has_dln=True,
                dln_state=st,
                dln_number=tok,
                state_inferred=False,
            )

    # 3. Michigan DLN/PID ([A-Z]\d{12} with optional spaces/dashes and optional MI/DL# prefix)
    mi_match = _MI_DLN_RE.search(cleaned)
    if mi_match:
        dln = _clean_dln_token(mi_match.group(1))
        before = cleaned[: mi_match.start()]
        after = cleaned[mi_match.end() :]
        owner = _clean_owner_fragment(f"{before} {after}")
        explicit_mi = bool(re.search(r"(?i)\b(?:MI|MICHIGAN)\b", mi_match.group(0)))
        return OwnerDlnSplit(
            raw=raw or "",
            owner_name=owner,
            has_dln=True,
            dln_state="MI",
            dln_number=dln,
            state_inferred=not explicit_mi,
        )

    for fuzzy_match in _MI_DLN_FUZZY_RE.finditer(cleaned):
        repaired = repair_mi_dln_token(fuzzy_match.group(1))
        if repaired:
            before = cleaned[: fuzzy_match.start()]
            after = cleaned[fuzzy_match.end() :]
            owner = _clean_owner_fragment(f"{before} {after}")
            explicit_mi = bool(re.search(r"(?i)\b(?:MI|MICHIGAN)\b", fuzzy_match.group(0)))
            return OwnerDlnSplit(
                raw=raw or "",
                owner_name=owner,
                has_dln=True,
                dln_state="MI",
                dln_number=repaired,
                state_inferred=not explicit_mi,
            )

    # 4. Explicitly labeled DL# / ID# / PID# (with optional 2-letter state prefix)
    labeled_match = _LABELED_DLN_RE.search(cleaned)
    if labeled_match:
        st = (labeled_match.group(1) or "").upper()
        tok = _clean_dln_token(labeled_match.group(2))
        if sum(c.isdigit() for c in tok) >= 4:
            before = cleaned[: labeled_match.start()]
            after = cleaned[labeled_match.end() :]
            owner = _clean_owner_fragment(f"{before} {after}")
            valid_st = st if st in US_STATE_CODES else "MI"
            return OwnerDlnSplit(
                raw=raw or "",
                owner_name=owner,
                has_dln=True,
                dln_state=valid_st,
                dln_number=tok,
                state_inferred=not (st and st in US_STATE_CODES),
            )

    # 5. Explicit MI 2-letter prefix + non-13-char license token containing >= 4 digits
    for st_match in _EXPLICIT_STATE_DLN_RE.finditer(cleaned):
        st = st_match.group(1).upper()
        tok = _clean_dln_token(st_match.group(2))
        if st in US_STATE_CODES and sum(c.isdigit() for c in tok) >= 4:
            before = cleaned[: st_match.start()]
            after = cleaned[st_match.end() :]
            owner = _clean_owner_fragment(f"{before} {after}")
            return OwnerDlnSplit(
                raw=raw or "",
                owner_name=owner,
                has_dln=True,
                dln_state=st,
                dln_number=tok,
                state_inferred=False,
            )

    # 5. Trailing bare alphanumeric ID token with >= 6 digits (e.g., "Jane Doe 123456789")
    bare_tail = re.search(r"(?:[,;/\-|\s]+)([A-Z0-9-]{7,18})$", cleaned, flags=re.IGNORECASE)
    if bare_tail:
        tok = _clean_dln_token(bare_tail.group(1))
        if sum(c.isdigit() for c in tok) >= 6:
            owner = _clean_owner_fragment(cleaned[: bare_tail.start()])
            return OwnerDlnSplit(
                raw=raw or "",
                owner_name=owner,
                has_dln=True,
                dln_state="MI",
                dln_number=tok,
                state_inferred=True,
            )

    # No DLN found in the combined string
    return OwnerDlnSplit(raw=raw or "", owner_name=_clean_owner_fragment(cleaned), has_dln=False)


def classify_ownership(owner_name: str) -> OwnershipClassification:
    """Infer Business vs. Individual ownership from clean owner_name."""
    cleaned = re.sub(r"\s+", " ", (owner_name or "").strip())
    if not cleaned:
        return OwnershipClassification(
            owner_name="",
            ownership_type="Individual",
            confidence=0.5,
        )

    upper = cleaned.upper()
    matched: list[str] = []

    for term in _STRONG_BUSINESS_TERMS:
        pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
        if re.search(pattern, upper):
            matched.append(term)

    if (
        re.search(r"(?<!\w)(?:&|AND)\s+SONS(?!\w)", upper)
        or re.search(r"(?<!\w)&\s*CO\.?(?!\w)", upper)
    ):
        matched.append("& SONS/CO")

    if matched:
        return OwnershipClassification(
            owner_name=cleaned,
            ownership_type="Business",
            confidence=0.95,
            matched_terms=matched,
        )

    # Two-token names like "John Ford" or "Mary Dodge" are common surnames, not dealerships
    surname_like_makes = {"FORD", "DODGE", "HONDA", "TOYOTA", "CHEVROLET"}
    word_count = len(cleaned.split())
    for term in _AUTO_BUSINESS_TERMS:
        pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
        if re.search(pattern, upper):
            if term in surname_like_makes and word_count <= 2:
                continue
            if term in surname_like_makes and " & " in upper and re.match(
                r"^[A-Z]+(?:\s+[A-Z]+)?\s+&\s+[A-Z]+(?:\s+[A-Z]+)?$", upper
            ):
                continue
            matched.append(term)

    if matched:
        return OwnershipClassification(
            owner_name=cleaned,
            ownership_type="Business",
            confidence=0.85,
            matched_terms=matched,
        )

    # Ampersand between multi-word phrases (not "John & Jane Smith" or "John Smith & Jane Doe")
    if (
        " & " in upper
        and word_count >= 4
        and not re.match(r"^[A-Z]+ & [A-Z]+ [A-Z]+$", upper)
        and not re.match(r"^[A-Z]+ [A-Z]+ & [A-Z]+ [A-Z]+$", upper)
    ):
        return OwnershipClassification(
            owner_name=cleaned,
            ownership_type="Business",
            confidence=0.7,
            matched_terms=["&"],
        )

    return OwnershipClassification(
        owner_name=cleaned,
        ownership_type="Individual",
        confidence=0.9,
        matched_terms=[],
    )


def split_person_name(full_name: str) -> PersonNameParts:
    """Split an applicant full name into First, Middle (optional), and Last Name."""
    cleaned = re.sub(r"\s+", " ", (full_name or "").strip())
    if not cleaned:
        return PersonNameParts(raw=full_name or "")

    # Handle "Last, First Middle [Suffix]" AND "First [Middle] Last, Jr."
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",", 1)]
        left_part, right_part = parts[0], parts[1]
        right_tokens = right_part.split()
        # If the trailing fragment after the comma is purely a suffix ("John Smith, Jr.")
        if (
            right_tokens
            and len(right_tokens) == 1
            and right_tokens[0].upper().rstrip(",.") in _NAME_SUFFIXES
        ):
            cleaned = f"{left_part} {right_tokens[0]}".strip()
        elif right_tokens:
            suffix = ""
            if len(right_tokens) >= 2 and right_tokens[-1].upper().rstrip(",.") in _NAME_SUFFIXES:
                suffix = right_tokens.pop()
            first = right_tokens[0]
            middle = " ".join(right_tokens[1:])
            last_name = f"{left_part} {suffix}".strip()
            return PersonNameParts(
                raw=full_name or "",
                first_name=first,
                middle_name=middle,
                last_name=last_name,
            )

    tokens = cleaned.split()
    if len(tokens) == 1:
        return PersonNameParts(raw=full_name or "", first_name=tokens[0])

    # Preserve suffix (Jr., Sr., III, etc.) attached to Last Name
    suffix = ""
    if len(tokens) >= 3 and tokens[-1].upper().rstrip(",") in _NAME_SUFFIXES:
        suffix = tokens.pop()

    if len(tokens) == 2:
        last_name = f"{tokens[1]} {suffix}".strip()
        return PersonNameParts(raw=full_name or "", first_name=tokens[0], last_name=last_name)

    first_name = tokens[0]
    last_name = f"{tokens[-1]} {suffix}".strip()
    middle_name = " ".join(tokens[1:-1])
    return PersonNameParts(
        raw=full_name or "",
        first_name=first_name,
        middle_name=middle_name,
        last_name=last_name,
    )


def _normalize_unit_type(raw_unit: str) -> str:
    upper = raw_unit.upper().rstrip(".")
    mapping = {
        "APARTMENT": "APT",
        "APT": "APT",
        "SUITE": "STE",
        "STE": "STE",
        "BUILDING": "BLDG",
        "BLDG": "BLDG",
        "FLOOR": "FL",
        "FL": "FL",
        "ROOM": "RM",
        "RM": "RM",
        "UNIT": "UNIT",
        "LOT": "LOT",
        "#": "UNIT",
    }
    return mapping.get(upper, upper)


def parse_address(
    street_raw: str,
    city_raw: str = "",
    state_raw: str = "",
    zip_raw: str = "",
    city_zip_combined: str = "",
    default_state: str = "MI",
) -> ParsedAddress:
    """Parse TR-13A or TR-13B address blocks into structured portal fields."""
    lines = [ln.strip() for ln in (street_raw or "").splitlines() if ln.strip()]
    street_line = lines[0] if lines else ""
    address_line_2 = ", ".join(lines[1:]) if len(lines) > 1 else ""

    unit_type = ""
    unit_number = ""

    # Check line 2 first for unit info, then street line
    unit_match = _UNIT_RE.search(address_line_2) if address_line_2 else None
    if unit_match:
        unit_type = _normalize_unit_type(unit_match.group(1))
        unit_number = unit_match.group(2).upper()
        leftover = address_line_2[: unit_match.start()].strip(" ,")
        address_line_2 = leftover
    else:
        unit_match = _UNIT_RE.search(street_line)
        if unit_match:
            unit_type = _normalize_unit_type(unit_match.group(1))
            unit_number = unit_match.group(2).upper()
            street_line = street_line[: unit_match.start()].strip(" ,")

    city = re.sub(r"\s+", " ", (city_raw or "").strip())
    raw_state_clean = (state_raw or "").strip()
    state = normalize_us_state(raw_state_clean) if raw_state_clean else ""
    if raw_state_clean and not state and len(raw_state_clean) == 2:
        state = raw_state_clean.upper()
    zip_code = (zip_raw or "").strip()
    state_inferred = False

    if city_zip_combined and (not city or not zip_code):
        cz_match = _CITY_STATE_ZIP_RE.match(city_zip_combined.strip())
        if cz_match:
            if not city:
                city = cz_match.group(1).strip(" ,")
            if not state and cz_match.group(2):
                cand_st = normalize_us_state(cz_match.group(2))
                if cand_st:
                    state = cand_st
            if not zip_code:
                zip_code = cz_match.group(3).strip()
        elif not city:
            city = city_zip_combined.strip()

    if not state:
        state = default_state.upper()
        state_inferred = True

    return ParsedAddress(
        street=street_line,
        city=city,
        state=state,
        zip_code=zip_code,
        unit_type=unit_type,
        unit_number=unit_number,
        address_line_2=address_line_2,
        state_inferred=state_inferred,
    )


def format_us_phone(raw: str) -> str:
    """Format a 10-digit (or 11-digit leading 1) US phone string as (XXX) XXX-XXXX."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return (raw or "").strip()
