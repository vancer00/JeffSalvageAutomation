"""Configuration & strict directory isolation for the Local Hub daemon (Issue #8)."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from shared.dates import DateFormat

load_dotenv()

def _env_int(name: str, default: int, *, min_val: int, max_val: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_val, min(max_val, int(raw)))
    except ValueError:
        return default


HUB_HOST = "127.0.0.1"
HUB_PORT = _env_int("HUB_PORT", 47821, min_val=1, max_val=65535)


class HubConfig(BaseModel):
    """Non-PII Local Hub runtime settings persisted under config/hub-config.json."""

    worker_url: str = Field(
        default_factory=lambda: os.getenv("INFERENCE_WORKER_URL", "http://192.168.1.100:47822")
    )
    worker_auth_token: str = Field(
        default_factory=lambda: os.getenv("INFERENCE_AUTH_TOKEN", "")
    )
    worker_mac_address: str = Field(
        default_factory=lambda: os.getenv("WORKER_MAC_ADDRESS", "")
    )
    worker_broadcast_ip: str = Field(
        default_factory=lambda: os.getenv("WORKER_BROADCAST_IP", "255.255.255.255")
    )
    session_retention_hours: int = Field(
        default_factory=lambda: _env_int(
            "HUB_SESSION_RETENTION_HOURS", 168, min_val=1, max_val=168
        ),
        ge=1,
        le=168,
    )
    date_formats: dict[str, DateFormat] = Field(
        default_factory=lambda: {
            "records_inspection_date": "DD-MM-YYYY",
            "physical_inspection_date": "DD-MM-YYYY",
            "lein_ncic_check_date": "DD-MM-YYYY",
        }
    )


def resolve_data_dir(override: Path | None = None) -> Path:
    """Resolve %LOCALAPPDATA%\\JeffAutomation (never inside app install dir or repo)."""
    if override is not None:
        return override
    env_override = os.getenv("JEFF_AUTOMATION_DATA_DIR")
    if env_override:
        return Path(env_override)
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "JeffAutomation"
    return Path.home() / ".jeff_automation"


def resolve_ui_dist_dir() -> Path:
    """Locate compiled ui/dist directory in both dev and PyInstaller frozen builds."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "ui" / "dist"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent.parent.parent / "ui" / "dist"


def load_or_create_local_token(config_dir: Path) -> str:
    """Persist a per-install random localhost secret to protect 127.0.0.1:47821."""
    config_dir.mkdir(parents=True, exist_ok=True)
    token_path = config_dir / "local-token.txt"
    if token_path.exists():
        existing = token_path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    token = secrets.token_hex(24)
    token_path.write_text(token, encoding="utf-8")
    return token
