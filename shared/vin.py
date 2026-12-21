"""Offline ISO 3779 VIN validator, WMI decoder, cross-checker & repair engine (Issue #2)."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

_VIN_TRANSLITERATION: dict[str, int] = {
    "0": 0,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
    "6": 6,
    "7": 7,
    "8": 8,
    "9": 9,
    "A": 1,
    "B": 2,
    "C": 3,
    "D": 4,
    "E": 5,
    "F": 6,
    "G": 7,
    "H": 8,
    "J": 1,
    "K": 2,
    "L": 3,
    "M": 4,
    "N": 5,
    "P": 7,
    "R": 9,
    "S": 2,
    "T": 3,
    "U": 4,
    "V": 5,
    "W": 6,
    "X": 7,
    "Y": 8,
    "Z": 9,
}

_VIN_WEIGHTS: tuple[int, ...] = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)

_ILLEGAL_MAP: dict[str, str] = {"O": "0", "I": "1", "Q": "0"}

# Ranked handwriting confusion pairs: lower cost = more probable mechanic handwriting mix-up
_HANDWRITING_CONFUSIONS: dict[str, tuple[tuple[str, int], ...]] = {
    "5": (("S", 1), ("6", 3)),
    "S": (("5", 1), ("8", 3)),
    "8": (("B", 1), ("3", 3), ("S", 3)),
    "B": (("8", 1), ("6", 3), ("R", 3)),
    "2": (("Z", 1), ("7", 3)),
    "Z": (("2", 1), ("7", 3)),
    "0": (("D", 1), ("U", 3), ("C", 3)),
    "D": (("0", 1), ("B", 3)),
    "4": (("A", 1), ("H", 3), ("9", 3)),
    "A": (("4", 1), ("H", 3)),
    "6": (("G", 1), ("B", 3), ("5", 3)),
    "G": (("6", 1), ("C", 2)),
    "1": (("7", 1), ("L", 2), ("J", 3), ("T", 3)),
    "7": (("1", 1), ("Z", 3), ("2", 3), ("T", 3)),
    "U": (("V", 1), ("0", 3)),
    "V": (("U", 1), ("Y", 2)),
    "C": (("G", 2), ("0", 3)),
    "M": (("N", 2), ("W", 3)),
    "N": (("M", 2), ("H", 3)),
    "L": (("1", 2),),
    "Y": (("V", 2),),
    "H": (("N", 3), ("A", 3), ("4", 3)),
    "P": (("R", 2), ("F", 3)),
    "R": (("P", 2), ("B", 3), ("K", 3)),
    "F": (("E", 2), ("P", 3)),
    "E": (("F", 2), ("3", 3)),
    "3": (("8", 3), ("E", 3)),
    "9": (("4", 3), ("G", 3)),
    "K": (("R", 3), ("X", 3)),
    "X": (("K", 3), ("Y", 3)),
    "J": (("1", 3), ("7", 3)),
    "T": (("7", 3), ("1", 3)),
    "W": (("M", 3), ("V", 3)),
}

_YEAR_CODES_1980_2009: dict[str, int] = {
    "A": 1980,
    "B": 1981,
    "C": 1982,
    "D": 1983,
    "E": 1984,
    "F": 1985,
    "G": 1986,
    "H": 1987,
    "J": 1988,
    "K": 1989,
    "L": 1990,
    "M": 1991,
    "N": 1992,
    "P": 1993,
    "R": 1994,
    "S": 1995,
    "T": 1996,
    "V": 1997,
    "W": 1998,
    "X": 1999,
    "Y": 2000,
    "1": 2001,
    "2": 2002,
    "3": 2003,
    "4": 2004,
    "5": 2005,
    "6": 2006,
    "7": 2007,
    "8": 2008,
    "9": 2009,
}

_YEAR_CODES_2010_2039: dict[str, int] = {
    code: year + 30 for code, year in _YEAR_CODES_1980_2009.items()
}

# Offline North American + common import WMI (positions 1-3) lookup
_WMI_MAKES: dict[str, str] = {
    "1FA": "Ford",
    "1FB": "Ford",
    "1FC": "Ford",
    "1FD": "Ford",
    "1FM": "Ford",
    "1FT": "Ford",
    "2FA": "Ford",
    "2FM": "Ford",
    "2FT": "Ford",
    "3FA": "Ford",
    "3FT": "Ford",
    "1G1": "Chevrolet",
    "2G1": "Chevrolet",
    "3G1": "Chevrolet",
    "1GC": "Chevrolet",
    "2GC": "Chevrolet",
    "3GC": "Chevrolet",
    "1GN": "Chevrolet",
    "2GN": "Chevrolet",
    "3GN": "Chevrolet",
    "KL1": "Chevrolet",
    "KL8": "Chevrolet",
    "1GT": "GMC",
    "2GT": "GMC",
    "3GT": "GMC",
    "1GK": "GMC",
    "2GK": "GMC",
    "3GK": "GMC",
    "1G4": "Buick",
    "2G4": "Buick",
    "3G4": "Buick",
    "KL4": "Buick",
    "1G6": "Cadillac",
    "1GY": "Cadillac",
    "1G2": "Pontiac",
    "2G2": "Pontiac",
    "5Y2": "Pontiac",
    "1C3": "Chrysler",
    "2C3": "Chrysler",
    "3C3": "Chrysler",
    "2C4": "Chrysler",
    "1B3": "Dodge",
    "1B7": "Dodge",
    "2B3": "Dodge",
    "1D3": "Dodge",
    "1D4": "Dodge",
    "1D7": "Dodge",
    "2D4": "Dodge",
    "3D4": "Dodge",
    "3D7": "Dodge",
    "1C6": "Ram",
    "3C6": "Ram",
    "1C4": "Jeep",
    "1J4": "Jeep",
    "1J8": "Jeep",
    "1HG": "Honda",
    "2HG": "Honda",
    "2HK": "Honda",
    "3CZ": "Honda",
    "5FN": "Honda",
    "5J6": "Honda",
    "5KB": "Honda",
    "JHM": "Honda",
    "SHH": "Honda",
    "19U": "Acura",
    "19V": "Acura",
    "5J8": "Acura",
    "JH4": "Acura",
    "1NX": "Toyota",
    "2T1": "Toyota",
    "2T3": "Toyota",
    "4T1": "Toyota",
    "4T3": "Toyota",
    "4T4": "Toyota",
    "5TB": "Toyota",
    "5TD": "Toyota",
    "5TF": "Toyota",
    "5YF": "Toyota",
    "JTD": "Toyota",
    "JTE": "Toyota",
    "JTM": "Toyota",
    "JTN": "Toyota",
    "JT2": "Toyota",
    "JT3": "Toyota",
    "2T2": "Lexus",
    "58A": "Lexus",
    "JTH": "Lexus",
    "JTJ": "Lexus",
    "1N4": "Nissan",
    "1N6": "Nissan",
    "3N1": "Nissan",
    "5N1": "Nissan",
    "JN1": "Nissan",
    "JN8": "Nissan",
    "5N3": "Infiniti",
    "JNK": "Infiniti",
    "KM8": "Hyundai",
    "KMH": "Hyundai",
    "5NM": "Hyundai",
    "5NP": "Hyundai",
    "KNA": "Kia",
    "KND": "Kia",
    "3KP": "Kia",
    "5XY": "Kia",
    "4S3": "Subaru",
    "4S4": "Subaru",
    "JF1": "Subaru",
    "JF2": "Subaru",
    "1YV": "Mazda",
    "3MZ": "Mazda",
    "JM1": "Mazda",
    "JM3": "Mazda",
    "1VW": "Volkswagen",
    "3VW": "Volkswagen",
    "WVG": "Volkswagen",
    "WVW": "Volkswagen",
    "WA1": "Audi",
    "WAU": "Audi",
    "WBA": "BMW",
    "WBS": "BMW",
    "WBX": "BMW",
    "5UX": "BMW",
    "5YM": "BMW",
    "WDB": "Mercedes-Benz",
    "WDD": "Mercedes-Benz",
    "W1K": "Mercedes-Benz",
    "W1N": "Mercedes-Benz",
    "4JG": "Mercedes-Benz",
    "55S": "Mercedes-Benz",
    "5YJ": "Tesla",
    "7SA": "Tesla",
    "7JR": "Volvo",
    "YV1": "Volvo",
    "YV4": "Volvo",
    "1L1": "Lincoln",
    "1LN": "Lincoln",
    "2LM": "Lincoln",
    "3LN": "Lincoln",
    "5LM": "Lincoln",
    "1ME": "Mercury",
    "2ME": "Mercury",
    "4M2": "Mercury",
    "4A3": "Mitsubishi",
    "4A4": "Mitsubishi",
    "JA3": "Mitsubishi",
    "JA4": "Mitsubishi",
    "1G0": "Opel",
    "1G8": "Saturn",
    "1G3": "Oldsmobile",
    "YS3": "Saab",
    "SAJ": "Jaguar",
    "SAL": "Land Rover",
    "WP0": "Porsche",
    "WP1": "Porsche",
}


class VinNormalization(BaseModel):
    """Cleaned VIN along with any automatic illegal-character substitutions."""

    raw: str
    normalized: str
    substitutions: list[str] = Field(default_factory=list)


class VinRepairCandidate(BaseModel):
    """Single-character handwriting fix suggestion passing ISO 3779 check-digit."""

    vin: str
    position: int  # 1-based position in VIN (1..17)
    original_char: str
    replacement_char: str
    score: int  # lower = better match
    decoded_year: int | None = None
    decoded_make: str | None = None


class VinValidationResult(BaseModel):
    """Full offline VIN validation, decode, and repair output."""

    raw: str
    normalized: str
    length: int
    is_standard_17: bool = False
    is_pre_1981_or_short: bool = False
    check_digit_valid: bool | None = None
    expected_check_digit: str = ""
    actual_check_digit: str = ""
    decoded_year: int | None = None
    decoded_make: str | None = None
    substitutions: list[str] = Field(default_factory=list)
    repair_candidates: list[VinRepairCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class VinCrossCheckResult(BaseModel):
    """Result of cross-checking multiple VIN sources across a form or packet."""

    primary_vin: str
    all_match: bool = True
    mismatches: list[str] = Field(default_factory=list)
    metadata_warnings: list[str] = Field(default_factory=list)


def normalize_vin(raw: str) -> VinNormalization:
    """Strip punctuation/whitespace, uppercase, and replace illegal VIN letters O/I/Q."""
    stripped = re.sub(r"[^A-Za-z0-9]", "", (raw or "").upper())
    chars: list[str] = []
    subs: list[str] = []
    for idx, ch in enumerate(stripped, start=1):
        if ch in _ILLEGAL_MAP:
            repl = _ILLEGAL_MAP[ch]
            subs.append(f"pos {idx}: {ch}->{repl}")
            chars.append(repl)
        else:
            chars.append(ch)
    return VinNormalization(raw=raw or "", normalized="".join(chars), substitutions=subs)


# Shared Stellantis WMIs that legitimately cover multiple sister brands
_WMI_SHARED_MAKES: dict[str, tuple[str, ...]] = {
    "1C3": ("Chrysler", "Dodge"),
    "2C3": ("Chrysler", "Dodge"),
    "3C3": ("Chrysler", "Dodge"),
    "2C4": ("Chrysler", "Dodge"),
    "1C4": ("Jeep", "Chrysler", "Dodge"),
    "1C6": ("Ram", "Dodge", "Chrysler"),
    "3C6": ("Ram", "Dodge", "Chrysler"),
}

_MAKE_ALIASES: dict[str, str] = {
    "chevy": "chevrolet",
    "vw": "volkswagen",
    "benz": "mercedes-benz",
    "mercedes": "mercedes-benz",
    "ram trucks": "ram",
}

_NON_VIN_SENTINELS: frozenset[str] = frozenset(
    {
        "UNABLETOLOCATE",
        "MISSING",
        "NOLABEL",
        "NONE",
        "NA",
        "UNKNOWN",
        "ILLEGIBLE",
        "NOTVISIBLE",
        "NOTFOUND",
        "DESTROYED",
        "REMOVED",
        "CORRODED",
        "RUSTED",
        "UNREADABLE",
    }
)


def _normalize_make_name(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip().lower())
    return _MAKE_ALIASES.get(cleaned, cleaned)


def _expand_expected_year(expected_year: str) -> int | None:
    s = (expected_year or "").strip()
    if not s.isdigit():
        return None
    val = int(s)
    if len(s) == 2:
        return 2000 + val if val <= 50 else 1900 + val
    return val


def _make_matches_wmi(expected_make: str, vin: str, decoded_make: str | None) -> bool:
    exp = _normalize_make_name(expected_make)
    if not exp or not decoded_make:
        return True
    shared = _WMI_SHARED_MAKES.get(vin[:3].upper())
    candidates = shared if shared else (decoded_make,)
    for cand in candidates:
        c = cand.lower()
        if exp in c or c in exp:
            return True
    return False


def compute_check_digit(vin: str) -> str:
    """Compute ISO 3779 / NHTSA position-9 check digit for a 17-character VIN."""
    cleaned = (vin or "").strip().upper()
    if len(cleaned) != 17:
        raise ValueError(f"VIN must be 17 characters to compute check digit, got {len(cleaned)}")
    total = 0
    for ch, weight in zip(cleaned, _VIN_WEIGHTS, strict=True):
        if ch not in _VIN_TRANSLITERATION:
            raise ValueError(f"Illegal character '{ch}' in VIN")
        total += _VIN_TRANSLITERATION[ch] * weight
    remainder = total % 11
    return "X" if remainder == 10 else str(remainder)


def decode_model_year(vin: str) -> int | None:
    """Decode model year from position 10 using position 7 for 1980-2009 vs 2010-2039."""
    cleaned = (vin or "").strip().upper()
    if len(cleaned) != 17:
        return None
    pos7 = cleaned[6]
    pos10 = cleaned[9]
    if pos7.isalpha():
        return _YEAR_CODES_2010_2039.get(pos10)
    if pos7.isdigit():
        return _YEAR_CODES_1980_2009.get(pos10)
    return None


def decode_wmi_make(vin: str) -> str | None:
    """Decode vehicle make from the 3-character World Manufacturer Identifier (offline)."""
    cleaned = (vin or "").strip().upper()
    if len(cleaned) < 3:
        return None
    return _WMI_MAKES.get(cleaned[:3])


def suggest_vin_repairs(
    normalized_vin: str,
    expected_year: str = "",
    expected_make: str = "",
    max_suggestions: int = 5,
) -> list[VinRepairCandidate]:
    """Generate ranked single-character handwriting repairs that pass ISO 3779 check-digit."""
    vin = (normalized_vin or "").strip().upper()
    if len(vin) != 17:
        return []
    if any(ch not in _VIN_TRANSLITERATION for ch in vin):
        return []

    expected_year_int = _expand_expected_year(expected_year)
    expected_make_clean = _normalize_make_name(expected_make)

    candidates: list[VinRepairCandidate] = []
    for idx, orig in enumerate(vin):
        confusions = _HANDWRITING_CONFUSIONS.get(orig, ())
        # Also allow replacing position 9 (check digit) directly with any valid check digit
        options: list[tuple[str, int]] = list(confusions)
        if idx == 8:
            try:
                exact_cd = compute_check_digit(vin)
                if exact_cd != orig and all(c != exact_cd for c, _ in options):
                    options.append((exact_cd, 2))
            except ValueError:
                pass

        for repl, base_cost in options:
            if repl == orig or repl not in _VIN_TRANSLITERATION:
                continue
            trial = vin[:idx] + repl + vin[idx + 1 :]
            try:
                if compute_check_digit(trial) != trial[8]:
                    continue
            except ValueError:
                continue

            dec_year = decode_model_year(trial)
            dec_make = decode_wmi_make(trial)
            score = base_cost * 10
            # Penalize altering WMI if original WMI was already known and new one isn't
            if idx < 3 and decode_wmi_make(vin) and not dec_make:
                score += 25
            # Reward matching known WMI / Year from form
            if dec_make:
                score -= 3
            if (
                expected_make_clean
                and dec_make
                and _make_matches_wmi(expected_make_clean, trial, dec_make)
            ):
                score -= 12
            if expected_year_int and dec_year in (
                expected_year_int,
                expected_year_int - 30,
                expected_year_int + 30,
            ):
                score -= 10
            elif expected_year_int and dec_year and dec_year != expected_year_int:
                score += 8

            candidates.append(
                VinRepairCandidate(
                    vin=trial,
                    position=idx + 1,
                    original_char=orig,
                    replacement_char=repl,
                    score=score,
                    decoded_year=dec_year,
                    decoded_make=dec_make,
                )
            )

    candidates.sort(key=lambda c: (c.score, c.position, c.vin))
    seen: set[str] = set()
    unique: list[VinRepairCandidate] = []
    for cand in candidates:
        if cand.vin not in seen:
            seen.add(cand.vin)
            unique.append(cand)
        if len(unique) >= max_suggestions:
            break
    return unique


def validate_vin(
    raw: str,
    expected_year: str = "",
    expected_make: str = "",
) -> VinValidationResult:
    """Validate a VIN offline using ISO 3779 check-digit math and return ranked repairs."""
    norm = normalize_vin(raw)
    vin = norm.normalized
    length = len(vin)
    warnings: list[str] = []

    if norm.substitutions:
        warnings.append(f"Auto-normalized illegal VIN letters: {', '.join(norm.substitutions)}")

    if length == 0:
        return VinValidationResult(
            raw=raw or "",
            normalized="",
            length=0,
            warnings=["VIN is empty"],
        )

    if length != 17:
        if 5 <= length <= 16:
            warnings.append(
                f"Non-standard VIN length ({length} chars); "
                "ISO 3779 check-digit skipped (pre-1981 or component ID)"
            )
            return VinValidationResult(
                raw=raw or "",
                normalized=vin,
                length=length,
                is_standard_17=False,
                is_pre_1981_or_short=True,
                substitutions=norm.substitutions,
                warnings=warnings,
            )
        warnings.append(f"Invalid VIN length ({length} chars; expected 17)")
        return VinValidationResult(
            raw=raw or "",
            normalized=vin,
            length=length,
            is_standard_17=False,
            substitutions=norm.substitutions,
            warnings=warnings,
        )

    expected_cd = compute_check_digit(vin)
    actual_cd = vin[8]
    cd_valid = actual_cd == expected_cd
    dec_year = decode_model_year(vin)
    dec_make = decode_wmi_make(vin)
    repairs: list[VinRepairCandidate] = []

    if not cd_valid:
        warnings.append(
            f"ISO 3779 check digit failed (pos 9 is '{actual_cd}', expected '{expected_cd}')"
        )
        repairs = suggest_vin_repairs(
            vin,
            expected_year=expected_year,
            expected_make=expected_make,
        )

    exp_year_int = _expand_expected_year(expected_year)
    if exp_year_int and dec_year:
        # Tolerate 30-year ISO cycle ambiguity (>10k GVWR / motorcycles reuse year codes)
        if exp_year_int != dec_year and abs(exp_year_int - dec_year) != 30:
            warnings.append(
                f"VIN year ({dec_year}) does not match form Year ({expected_year.strip()})"
            )
    if expected_make and dec_make and not _make_matches_wmi(expected_make, vin, dec_make):
        warnings.append(
            f"VIN make ({dec_make}) does not match form Make ({expected_make.strip()})"
        )

    return VinValidationResult(
        raw=raw or "",
        normalized=vin,
        length=17,
        is_standard_17=True,
        check_digit_valid=cd_valid,
        expected_check_digit=expected_cd,
        actual_check_digit=actual_cd,
        decoded_year=dec_year,
        decoded_make=dec_make,
        substitutions=norm.substitutions,
        repair_candidates=repairs,
        warnings=warnings,
    )


def cross_check_tr13a_vins(
    page1_vin: str,
    page3_vin: str,
    expected_year: str = "",
    expected_make: str = "",
) -> VinCrossCheckResult:
    """Cross-check TR-13A Page 1 Applicant VIN against Page 3 Mechanic VIN + Year/Make."""
    p1 = validate_vin(page1_vin, expected_year=expected_year, expected_make=expected_make)
    p3 = validate_vin(page3_vin)
    mismatches: list[str] = []
    if p1.normalized and p3.normalized and p1.normalized != p3.normalized:
        mismatches.append(
            f"TR-13A Page 1 VIN ({p1.normalized}) != Page 3 Mechanic VIN ({p3.normalized})"
        )
    return VinCrossCheckResult(
        primary_vin=p1.normalized or p3.normalized,
        all_match=len(mismatches) == 0,
        mismatches=mismatches,
        metadata_warnings=p1.warnings if p1.normalized else p3.warnings,
    )


def _is_non_vin_sentinel(raw: str) -> bool:
    alnum = re.sub(r"[^A-Za-z0-9]", "", (raw or "").upper())
    return not alnum or alnum in _NON_VIN_SENTINELS


def cross_check_tr13b_vins(
    public_vin: str,
    unibody_vin: str = "",
    frame_vin: str = "",
    fed_cert_vin: str = "",
) -> VinCrossCheckResult:
    """Cross-check TR-13B Public VIN against secondary 17-char VINs on Page 5."""
    pub = "" if _is_non_vin_sentinel(public_vin) else normalize_vin(public_vin).normalized
    mismatches: list[str] = []
    checks = (
        ("Unibody/Secondary VIN", unibody_vin),
        ("Frame/Secondary VIN", frame_vin),
        ("Federal Cert Label VIN", fed_cert_vin),
    )
    cleaned_secondaries: list[tuple[str, str]] = []
    for label, raw_val in checks:
        if _is_non_vin_sentinel(raw_val):
            continue
        cleaned = normalize_vin(raw_val).normalized
        if not cleaned:
            continue
        cleaned_secondaries.append((label, cleaned))

    ref_vin = pub
    ref_label = "Public VIN"
    if not ref_vin:
        # When Public VIN is blank, still cross-check secondary VINs against the first full/best one
        full_secs = [(lbl, val) for lbl, val in cleaned_secondaries if len(val) == 17]
        if full_secs:
            ref_label, ref_vin = full_secs[0]
        elif cleaned_secondaries:
            ref_label, ref_vin = cleaned_secondaries[0]

    for label, cleaned in cleaned_secondaries:
        if not ref_vin or (not pub and label == ref_label and cleaned == ref_vin):
            continue
        # Only flag full 17-char VIN mismatches (partial/derivative frame/unibody numbers are valid
        # when they are a trailing substring of the reference VIN)
        if len(cleaned) == 17:
            if cleaned != ref_vin:
                mismatches.append(f"{label} ({cleaned}) != {ref_label} ({ref_vin})")
        elif len(cleaned) >= 6 and cleaned not in ref_vin:
            mismatches.append(
                f"{label} ({cleaned}) does not match trailing digits of {ref_label} ({ref_vin})"
            )

    pub_check = validate_vin(pub if pub else ref_vin)
    return VinCrossCheckResult(
        primary_vin=pub or ref_vin,
        all_match=len(mismatches) == 0,
        mismatches=mismatches,
        metadata_warnings=pub_check.warnings,
    )
