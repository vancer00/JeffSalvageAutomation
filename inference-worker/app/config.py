"""Configuration for the stateless LAN RTX 4080 inference worker."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

load_dotenv()

LogFormat = Literal["jsonl", "csv", "both"]


def default_releases_dir() -> Path:
    """Resolve the default 4080 LAN releases directory (never inside the git repo)."""
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "JeffAutomationServer" / "releases"
    return Path.home() / ".jeff_automation_server" / "releases"


def default_logs_dir() -> Path:
    """Resolve the default 4080 PII-free page log directory (never inside the git repo)."""
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "JeffAutomationServer" / "logs"
    return Path.home() / ".jeff_automation_server" / "logs"


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _parse_int(raw: str | None, default: int) -> int:
    cleaned = (raw or "").strip()
    if not cleaned:
        return default
    try:
        return int(cleaned)
    except ValueError:
        return default


def _parse_float(raw: str | None, default: float) -> float:
    cleaned = (raw or "").strip()
    if not cleaned:
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


def _parse_log_format(raw: str | None) -> LogFormat:
    val = (raw or "both").strip().lower()
    if val in {"jsonl", "csv", "both"}:
        return val  # type: ignore[return-value]
    return "both"


@dataclass(frozen=True)
class WorkerSettings:
    """Runtime settings for inference-worker (never logs tokens or PII)."""

    worker_host: str = "0.0.0.0"
    worker_port: int = 47822
    auth_token: str = ""
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_vision_model: str = "qwen3-vl:4b-instruct"
    ollama_tr13b_model: str = "qwen3.5:9b"
    ollama_num_predict: int = 2048
    ollama_keep_alive: str = "10m"
    ollama_timeout_seconds: float = 120.0
    releases_dir: Path = field(default_factory=default_releases_dir)
    page_log_enabled: bool = True
    page_log_dir: Path = field(default_factory=default_logs_dir)
    page_log_format: LogFormat = "both"
    page_log_retention_days: int = 30
    slow_page_ms: int = 10000

    @classmethod
    def from_env(cls) -> WorkerSettings:
        raw_rel = (os.getenv("WORKER_RELEASES_DIR") or "").strip()
        rel_dir = Path(raw_rel).expanduser() if raw_rel else default_releases_dir()
        raw_log = (os.getenv("WORKER_LOG_DIR") or "").strip()
        log_dir = Path(raw_log).expanduser() if raw_log else default_logs_dir()
        vision_model = (
            os.getenv("OLLAMA_VISION_MODEL") or "qwen3-vl:4b-instruct"
        ).strip() or "qwen3-vl:4b-instruct"
        raw_tr13b = (os.getenv("OLLAMA_TR13B_MODEL") or "").strip()
        if not raw_tr13b:
            tr13b_model = "qwen3.5:9b"
        elif raw_tr13b.lower() == "same":
            tr13b_model = vision_model
        else:
            tr13b_model = raw_tr13b
        return cls(
            worker_host=(os.getenv("WORKER_HOST") or "0.0.0.0").strip() or "0.0.0.0",
            worker_port=_parse_int(os.getenv("WORKER_PORT"), 47822),
            auth_token=(os.getenv("INFERENCE_AUTH_TOKEN") or "").strip(),
            ollama_host=(os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/"),
            ollama_vision_model=vision_model,
            ollama_tr13b_model=tr13b_model,
            ollama_num_predict=max(256, _parse_int(os.getenv("OLLAMA_NUM_PREDICT"), 2048)),
            ollama_keep_alive=(os.getenv("OLLAMA_KEEP_ALIVE") or "10m").strip() or "10m",
            ollama_timeout_seconds=max(5.0, _parse_float(os.getenv("OLLAMA_TIMEOUT_SECONDS"), 120)),
            releases_dir=rel_dir,
            page_log_enabled=_parse_bool(os.getenv("WORKER_PAGE_LOG_ENABLED"), True),
            page_log_dir=log_dir,
            page_log_format=_parse_log_format(os.getenv("WORKER_LOG_FORMAT")),
            page_log_retention_days=max(0, _parse_int(os.getenv("WORKER_LOG_RETENTION_DAYS"), 30)),
            slow_page_ms=max(100, _parse_int(os.getenv("WORKER_SLOW_PAGE_MS"), 10000)),
        )
