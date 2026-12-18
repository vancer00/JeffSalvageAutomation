"""Stateless, RAM-only FastAPI vision worker for the LAN RTX 4080 PC (Issue #6).

Hard privacy invariants:
- Never writes uploaded images, temp files, or PII to disk.
- Requires Bearer token auth on all extraction/classification routes.
- Disables request-body logging and minimizes stdout metadata.
"""

from __future__ import annotations

import hmac
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from shared.schemas import DocumentKind
from shared.version import APP_VERSION, normalize_version, parse_semver

from .config import WorkerSettings
from .extractor import PageExtractor, VisionClientProtocol
from .ollama_client import OllamaVisionClient

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _load_published_release(releases_dir: Path) -> tuple[dict[str, Any], Path] | None:
    """Load and validate update-manifest.json + zip strictly inside releases_dir (read-only)."""
    manifest_path = releases_dir / "update-manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None

    version = normalize_version(str(raw.get("version", "")))
    try:
        parse_semver(version)
    except ValueError:
        return None

    filename = str(raw.get("filename", "")).strip()
    if (
        not filename
        or Path(filename).name != filename
        or "/" in filename
        or "\\" in filename
        or filename in {".", ".."}
    ):
        return None

    sha256 = str(raw.get("sha256", "")).strip().lower()
    if not _SHA256_RE.fullmatch(sha256):
        return None

    try:
        root_resolved = releases_dir.resolve()
        zip_path = (releases_dir / filename).resolve()
    except OSError:
        return None
    if zip_path.parent != root_resolved or not zip_path.is_file():
        return None

    try:
        actual_size = zip_path.stat().st_size
    except OSError:
        return None

    size_bytes = raw.get("size_bytes")
    if isinstance(size_bytes, int) and size_bytes > 0 and size_bytes != actual_size:
        return None

    meta = {
        "available": True,
        "version": version,
        "filename": filename,
        "sha256": sha256,
        "size_bytes": actual_size,
        "built_at": str(raw.get("built_at", "") or ""),
        "notes": str(raw.get("notes", "") or ""),
    }
    return meta, zip_path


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
        version=APP_VERSION,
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
            "version": APP_VERSION,
            "model": cfg.ollama_vision_model,
            "keep_alive": cfg.ollama_keep_alive,
            "ollama_reachable": ollama_ok,
        }

    @app.get("/v1/updates/latest", dependencies=[Depends(require_bearer_auth)])
    async def get_latest_update() -> dict[str, Any]:
        loaded = _load_published_release(cfg.releases_dir)
        if loaded is None:
            return {"available": False}
        meta, _ = loaded
        return meta

    @app.get("/v1/updates/download", dependencies=[Depends(require_bearer_auth)])
    async def download_latest_update() -> FileResponse:
        loaded = _load_published_release(cfg.releases_dir)
        if loaded is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No published update package found on worker",
            )
        meta, zip_path = loaded
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=meta["filename"],
            headers={
                "X-Update-Version": meta["version"],
                "X-Update-SHA256": meta["sha256"],
            },
        )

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
