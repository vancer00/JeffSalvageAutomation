"""Async RAM-only Ollama client with automatic VRAM unload (OLLAMA_KEEP_ALIVE=3m)."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx

from .config import WorkerSettings

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_model_json(raw_text: str) -> dict[str, Any]:
    """Parse JSON returned by the vision model, tolerating optional markdown fences."""
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        match = _JSON_BLOCK_RE.search(cleaned)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}


class OllamaVisionClient:
    """Stateless client communicating strictly with local Ollama on 127.0.0.1:11434."""

    def __init__(self, settings: WorkerSettings) -> None:
        self._settings = settings

    async def is_healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                resp = await client.get(f"{self._settings.ollama_host}/api/tags")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def generate_json(self, prompt: str, images_png: list[bytes]) -> dict[str, Any]:
        """Send one or more in-memory PNG buffers to Ollama /api/chat and parse JSON output."""
        b64_images = [base64.b64encode(buf).decode("ascii") for buf in images_png]
        payload: dict[str, Any] = {
            "model": self._settings.ollama_vision_model,
            "stream": False,
            "format": "json",
            "keep_alive": self._settings.ollama_keep_alive,
            "options": {"temperature": 0.0},
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": b64_images,
                }
            ],
        }
        async with httpx.AsyncClient(
            timeout=self._settings.ollama_timeout_seconds, trust_env=False
        ) as client:
            resp = await client.post(
                f"{self._settings.ollama_host}/api/chat",
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data.get("message", {}).get("content", "")
            return parse_model_json(content)
