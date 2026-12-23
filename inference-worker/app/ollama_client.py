"""Async RAM-only Ollama client with VRAM status & per-request telemetry (#46, #47)."""

from __future__ import annotations

import base64
import io
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx
from PIL import Image, UnidentifiedImageError

from .config import WorkerSettings

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_JSON_DECODER = json.JSONDecoder()


@dataclass
class OllamaTelemetry:
    """Per-page Ollama timing & token accumulator (isolated per async task via ContextVar)."""

    calls: int = 0
    load_ms: int = 0
    eval_ms: int = 0
    prompt_tokens: int = 0
    eval_tokens: int = 0
    json_parse_failed: bool = False
    models_used: list[str] = field(default_factory=list)

    def record_response(
        self,
        data: dict[str, Any],
        *,
        parse_failed: bool,
        model: str = "",
    ) -> None:
        self.calls += 1
        load_ns = int(data.get("load_duration") or 0)
        prompt_ns = int(data.get("prompt_eval_duration") or 0)
        eval_ns = int(data.get("eval_duration") or 0)
        self.load_ms += max(0, int(round(load_ns / 1_000_000)))
        self.eval_ms += max(0, int(round((prompt_ns + eval_ns) / 1_000_000)))
        self.prompt_tokens += max(0, int(data.get("prompt_eval_count") or 0))
        self.eval_tokens += max(0, int(data.get("eval_count") or 0))
        if parse_failed:
            self.json_parse_failed = True
        if model and model not in self.models_used:
            self.models_used.append(model)


_active_telemetry: ContextVar[OllamaTelemetry | None] = ContextVar(
    "jeff_ollama_telemetry", default=None
)


@contextmanager
def capture_ollama_telemetry() -> Iterator[OllamaTelemetry]:
    """Bind a fresh OllamaTelemetry accumulator to the current async request context."""
    acc = OllamaTelemetry()
    token = _active_telemetry.set(acc)
    try:
        yield acc
    finally:
        _active_telemetry.reset(token)


def parse_model_json_with_status(raw_text: str) -> tuple[dict[str, Any], bool]:
    """Parse JSON returned by the vision model, returning (dict, parse_failed)."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()
    if not cleaned:
        return {}, True
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed, False
        return {}, True
    except json.JSONDecodeError:
        pos = 0
        while True:
            idx = cleaned.find("{", pos)
            if idx < 0:
                return {}, True
            try:
                parsed, _end = _JSON_DECODER.raw_decode(cleaned, idx)
                if isinstance(parsed, dict):
                    return parsed, False
            except json.JSONDecodeError:
                pass
            pos = idx + 1


def parse_model_json(raw_text: str) -> dict[str, Any]:
    """Parse JSON returned by the vision model, tolerating optional markdown fences."""
    parsed, _ = parse_model_json_with_status(raw_text)
    return parsed


class OllamaVisionClient:
    """Stateless client communicating strictly with local Ollama on 127.0.0.1:11434."""

    def __init__(self, settings: WorkerSettings) -> None:
        self._settings = settings
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self._settings.ollama_timeout_seconds,
                trust_env=False,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def is_healthy(self) -> bool:
        try:
            resp = await self._get_client().get(
                f"{self._settings.ollama_host}/api/tags", timeout=3.0
            )
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def get_vram_status(self) -> dict[str, Any]:
        """Query local Ollama /api/ps to report whether a model is loaded in GPU VRAM."""
        try:
            resp = await self._get_client().get(
                f"{self._settings.ollama_host}/api/ps", timeout=3.0
            )
            if resp.status_code != 200:
                return {"reachable": False, "loaded": False, "models": []}
            data = resp.json()
            raw_models = data.get("models") if isinstance(data, dict) else []
            models: list[dict[str, Any]] = []
            for item in raw_models or []:
                if not isinstance(item, dict):
                    continue
                size_vram = int(item.get("size_vram") or 0)
                models.append(
                    {
                        "name": str(item.get("name") or item.get("model") or ""),
                        "size_vram_mb": round(size_vram / (1024 * 1024), 1),
                        "expires_at": str(item.get("expires_at") or ""),
                    }
                )
            return {
                "reachable": True,
                "loaded": len(models) > 0,
                "models": models,
            }
        except (httpx.HTTPError, ValueError):
            return {"reachable": False, "loaded": False, "models": []}

    async def generate_json(
        self,
        prompt: str,
        images_png: list[bytes],
        *,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Send one or more in-memory PNG/JPEG buffers to Ollama /api/chat and parse JSON."""
        # Guard against ollama#17321 frame-merge bug on identical-dimension multi-image calls.
        if len(images_png) > 1:
            dims: list[tuple[int, int]] = []
            for buf in images_png:
                try:
                    with Image.open(io.BytesIO(buf)) as im:
                        dims.append(im.size)
                except (UnidentifiedImageError, OSError):
                    dims.append((-1, -1))
            if len(set(dims)) < len(dims):
                raise ValueError(
                    "Refused to send identical-dimension multi-image request to Ollama "
                    "(ollama#17321 frame-merge bug). Send separate single-image calls instead."
                )

        target_model = (model or self._settings.ollama_vision_model).strip()
        b64_images = [base64.b64encode(buf).decode("ascii") for buf in images_png]
        payload: dict[str, Any] = {
            "model": target_model,
            "stream": False,
            "think": False,
            "format": "json",
            "keep_alive": self._settings.ollama_keep_alive,
            "options": {
                "temperature": 0.0,
                "num_ctx": 8192,
                "num_predict": self._settings.ollama_num_predict,
            },
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": b64_images,
                }
            ],
        }
        resp = await self._get_client().post(
            f"{self._settings.ollama_host}/api/chat",
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        msg = data.get("message") if isinstance(data, dict) else None
        content = msg.get("content", "") if isinstance(msg, dict) else ""
        if not isinstance(content, str):
            content = ""
        parsed, parse_failed = parse_model_json_with_status(content)
        acc = _active_telemetry.get()
        if acc is not None:
            acc.record_response(
                data if isinstance(data, dict) else {},
                parse_failed=parse_failed,
                model=target_model,
            )
        return parsed
