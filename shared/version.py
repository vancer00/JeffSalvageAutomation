"""Single canonical application version and semver helpers (Issue #48)."""

from __future__ import annotations

import re

APP_VERSION = "1.0.14"

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$", re.IGNORECASE)


def normalize_version(version: str) -> str:
    """Strip whitespace and optional leading 'v' prefix from a version string."""
    return (version or "").strip().lstrip("vV")


def parse_semver(version: str) -> tuple[int, int, int]:
    """Parse a strict MAJOR.MINOR.PATCH version string (optional leading 'v').

    Raises ValueError if the input is not a valid 3-part numeric version.
    """
    match = _SEMVER_RE.fullmatch((version or "").strip())
    if not match:
        raise ValueError(f"Invalid semantic version: {version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True strictly when candidate is a higher semver than current."""
    try:
        return parse_semver(candidate) > parse_semver(current)
    except ValueError:
        return False
