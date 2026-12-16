"""Configuration for the stateless LAN RTX 4080 inference worker."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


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

    @classmethod
    def from_env(cls) -> WorkerSettings:
        return cls(
            worker_host=os.getenv("WORKER_HOST", "0.0.0.0"),
            worker_port=int(os.getenv("WORKER_PORT", "47822")),
            auth_token=os.getenv("INFERENCE_AUTH_TOKEN", ""),
            ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
            ollama_vision_model=os.getenv("OLLAMA_VISION_MODEL", "qwen3-vl:4b-instruct"),
            ollama_keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "10m"),
            ollama_timeout_seconds=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120")),
        )
