"""Stateless, RAM-only FastAPI vision worker for the LAN RTX 4080 PC (Issue #6).

Hard privacy invariants:
- Never writes uploaded images, temp files, or PII to disk.
- Requires Bearer token auth on all extraction/classification routes.
- Disables request-body logging and minimizes stdout metadata.
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status

from shared.schemas import DocumentKind

from .config import WorkerSettings
from .extractor import PageExtractor, VisionClientProtocol
from .ollama_client import OllamaVisionClient


def create_worker_app(
    settings: WorkerSettings | None = None,
    vision_client: VisionClientProtocol | None = None,
) -> FastAPI:
    """Create the stateless FastAPI application (supports injected mock client for tests)."""
    cfg = settings or WorkerSettings.from_env()
    ollama = vision_client or OllamaVisionClient(cfg)
    extractor = PageExtractor(ollama)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if hasattr(ollama, "aclose"):
                await ollama.aclose()

    app = FastAPI(
        title="JeffAutomation LAN Inference Worker",
        version="0.3.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    def require_bearer_auth(authorization: str | None = Header(default=None)) -> None:
        if not cfg.auth_token:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="INFERENCE_AUTH_TOKEN is not configured on worker",
            )
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        provided = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(provided, cfg.auth_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Bearer token",
            )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        ollama_ok = (
            await ollama.is_healthy() if hasattr(ollama, "is_healthy") else True
        )
        return {
            "status": "ok" if ollama_ok else "degraded",
            "model": cfg.ollama_vision_model,
            "keep_alive": cfg.ollama_keep_alive,
            "ollama_reachable": ollama_ok,
        }

    @app.post("/v1/classify", dependencies=[Depends(require_bearer_auth)])
    async def classify_page(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty image upload")
        return await extractor.classify_page(raw_bytes)

    @app.post("/v1/extract-page", dependencies=[Depends(require_bearer_auth)])
    async def extract_page(
        file: Annotated[UploadFile, File()],
        kind_hint: Annotated[DocumentKind | None, Form()] = None,
    ) -> dict[str, Any]:
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty image upload")
        return await extractor.extract_page(raw_bytes, kind_hint=kind_hint)

    return app


app = create_worker_app()
