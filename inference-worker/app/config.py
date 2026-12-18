"""Configuration for the stateless LAN RTX 4080 inference worker."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def default_releases_dir() -> Path:
    """Resolve the default 4080 LAN releases directory (never inside the git repo)."""
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "JeffAutomationServer" / "releases"
    return Path.home() / ".jeff_automation_server" / "releases"


@dataclass(frozen=True)
class WorkerSettings:
    """Runtime settings for inference-worker (never logs tokens or PII)."""

    worker_host: str = "0.0.0.0"
    worker_port: int = 47822
    auth_token: str = ""
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_vision_model: str = "qwen3-vl:4b-instruct"
    ollama_keep_alive: str = "10m"
    ollama_timeout_seconds: float = 120.0
    releases_dir: Path = field(default_factory=default_releases_dir)

    @classmethod
    def from_env(cls) -> WorkerSettings:
        raw_rel = (os.getenv("WORKER_RELEASES_DIR") or "").strip()
        rel_dir = Path(raw_rel).expanduser() if raw_rel else default_releases_dir()
        return cls(
            worker_host=os.getenv("WORKER_HOST", "0.0.0.0"),
            worker_port=int(os.getenv("WORKER_PORT", "47822")),
            auth_token=os.getenv("INFERENCE_AUTH_TOKEN", ""),
            ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
            ollama_vision_model=os.getenv("OLLAMA_VISION_MODEL", "qwen3-vl:4b-instruct"),
            ollama_keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "10m"),
            ollama_timeout_seconds=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120")),
            releases_dir=rel_dir,
        )
