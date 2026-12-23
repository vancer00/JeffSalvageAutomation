"""Stateless, RAM-only FastAPI vision worker for the LAN RTX 4080 PC (Issue #6, #46, #47, #48).

Hard privacy invariants:
- Never writes uploaded images, temp files, or PII to disk.
- Writes ONLY PII-free operational page metadata to rotating local logs outside the repo.
- Requires Bearer token auth on all extraction/classification/update routes.
- Locks /monitor strictly to loopback (127.0.0.1 / ::1).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from PIL import UnidentifiedImageError
from starlette.formparsers import MultiPartParser

from shared.schemas import DocumentKind
from shared.version import APP_VERSION, normalize_version, parse_semver

from .config import WorkerSettings
from .extractor import PageExtractor, VisionClientProtocol
from .monitor import build_monitor_router
from .ollama_client import OllamaVisionClient, capture_ollama_telemetry
from .page_logger import PageActivityLogger

# Keep all multipart uploads strictly in RAM (prevent >1 MB PII spills to %TEMP%) (#51)
MultiPartParser.spool_max_size = 0
MAX_UPLOAD_BODY_BYTES = 25 * 1024 * 1024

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
    page_logger: PageActivityLogger | None = None,
) -> FastAPI:
    """Create the stateless FastAPI application (supports injected mock client for tests)."""
    cfg = settings or WorkerSettings.from_env()
    ollama = vision_client or OllamaVisionClient(cfg)
    extractor = PageExtractor(ollama, tr13b_model=cfg.ollama_tr13b_model)
    logger = page_logger or PageActivityLogger(
        cfg.page_log_dir,
        enabled=cfg.page_log_enabled,
        log_format=cfg.page_log_format,
        retention_days=cfg.page_log_retention_days,
        slow_page_ms=cfg.slow_page_ms,
    )
    started_monotonic = time.monotonic()
    in_flight_pages = 0
    last_ollama_reachable: bool | None = None

    async def _check_ollama_health() -> bool:
        nonlocal last_ollama_reachable
        ok = await ollama.is_healthy() if hasattr(ollama, "is_healthy") else True
        if last_ollama_reachable is not None and ok != last_ollama_reachable:
            logger.log_server_event("ollama_status_change", ollama_reachable=ok)
        last_ollama_reachable = ok
        return ok

    async def _get_vram_status() -> dict[str, Any]:
        if hasattr(ollama, "get_vram_status"):
            return await ollama.get_vram_status()
        return {"reachable": True, "loaded": False, "models": []}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.prune_old_logs()
        logger.log_server_event(
            "startup",
            version=APP_VERSION,
            model=cfg.ollama_vision_model,
            tr13b_model=cfg.ollama_tr13b_model,
            keep_alive=cfg.ollama_keep_alive,
            retention_days=cfg.page_log_retention_days,
        )
        try:
            yield
        finally:
            logger.log_server_event("shutdown", version=APP_VERSION)
            if hasattr(ollama, "aclose"):
                await ollama.aclose()

    app = FastAPI(
        title="JeffAutomation LAN Inference Worker",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.page_logger = logger

    @app.middleware("http")
    async def enforce_max_upload_size(request: Request, call_next: Any) -> Any:
        if request.method in {"POST", "PUT"}:
            cl = request.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > MAX_UPLOAD_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Upload payload exceeds 25 MB RAM limit"},
                )
        return await call_next(request)

    def require_bearer_auth(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> None:
        client_ip = request.client.host if request.client else ""
        endpoint = request.url.path
        if not cfg.auth_token:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="INFERENCE_AUTH_TOKEN is not configured on worker",
            )
        if not authorization or not authorization.startswith("Bearer "):
            logger.log_server_event(
                "auth_failure",
                endpoint=endpoint,
                reason="missing_bearer_token",
                client_ip=client_ip,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        provided = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(provided, cfg.auth_token):
            logger.log_server_event(
                "auth_failure",
                endpoint=endpoint,
                reason="invalid_bearer_token",
                client_ip=client_ip,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Bearer token",
            )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        ollama_ok = await _check_ollama_health()
        return {
            "status": "ok" if ollama_ok else "degraded",
            "version": APP_VERSION,
            "model": cfg.ollama_vision_model,
            "tr13b_model": cfg.ollama_tr13b_model,
            "keep_alive": cfg.ollama_keep_alive,
            "ollama_reachable": ollama_ok,
            "page_logging_enabled": cfg.page_log_enabled,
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
    async def classify_page(
        file: Annotated[UploadFile, File()],
        x_job_id: Annotated[str | None, Header(alias="X-Job-Id")] = None,
    ) -> dict[str, Any]:
        nonlocal in_flight_pages
        t0 = time.perf_counter()
        raw_bytes = await file.read()
        img_len = len(raw_bytes)
        if not raw_bytes:
            logger.log_page(
                endpoint="/v1/classify",
                status="error",
                http_status=400,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                image_bytes=0,
                model=cfg.ollama_vision_model,
                job_id=x_job_id,
                error_type="EmptyImageUpload",
            )
            raise HTTPException(status_code=400, detail="Empty image upload")

        in_flight_pages += 1
        page_status = "ok"
        http_code = 200
        err_type = ""
        result: dict[str, Any] = {}
        try:
            with capture_ollama_telemetry() as tel:
                result = await extractor.classify_page(raw_bytes)
            return result
        except asyncio.CancelledError:
            page_status = "error"
            http_code = 499
            err_type = "CancelledError"
            raise
        except UnidentifiedImageError:
            page_status = "error"
            http_code = 400
            err_type = "UnidentifiedImageError"
            raise HTTPException(status_code=400, detail="Unsupported or corrupt image") from None
        except httpx.TimeoutException:
            page_status = "error"
            http_code = 504
            err_type = "TimeoutException"
            raise HTTPException(status_code=504, detail="Local Ollama timed out") from None
        except httpx.HTTPError:
            page_status = "error"
            http_code = 502
            err_type = "OllamaHTTPError"
            raise HTTPException(status_code=502, detail="Local Ollama request failed") from None
        except HTTPException as exc:
            page_status = "error"
            http_code = exc.status_code
            err_type = type(exc).__name__
            raise
        except Exception as exc:
            page_status = "error"
            http_code = 500
            err_type = type(exc).__name__
            raise HTTPException(
                status_code=500, detail=f"Internal worker error ({err_type})"
            ) from None
        finally:
            in_flight_pages = max(0, in_flight_pages - 1)
            logger.log_page(
                endpoint="/v1/classify",
                status=page_status,
                http_status=http_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                image_bytes=img_len,
                model=cfg.ollama_vision_model,
                job_id=x_job_id,
                kind=str(result.get("kind", "")),
                classification_confidence=result.get("confidence"),
                ollama_calls=tel.calls,
                ollama_load_ms=tel.load_ms,
                ollama_eval_ms=tel.eval_ms,
                prompt_tokens=tel.prompt_tokens,
                eval_tokens=tel.eval_tokens,
                json_parse_failed=tel.json_parse_failed,
                error_type=err_type,
            )

    @app.post("/v1/extract-page", dependencies=[Depends(require_bearer_auth)])
    async def extract_page(
        file: Annotated[UploadFile, File()],
        kind_hint: Annotated[DocumentKind | None, Form()] = None,
        x_job_id: Annotated[str | None, Header(alias="X-Job-Id")] = None,
    ) -> dict[str, Any]:
        nonlocal in_flight_pages
        t0 = time.perf_counter()
        raw_bytes = await file.read()
        img_len = len(raw_bytes)
        if not raw_bytes:
            logger.log_page(
                endpoint="/v1/extract-page",
                status="error",
                http_status=400,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                image_bytes=0,
                model=cfg.ollama_vision_model,
                job_id=x_job_id,
                kind_hint=kind_hint,
                error_type="EmptyImageUpload",
            )
            raise HTTPException(status_code=400, detail="Empty image upload")

        in_flight_pages += 1
        page_status = "ok"
        http_code = 200
        err_type = ""
        result: dict[str, Any] = {}
        try:
            with capture_ollama_telemetry() as tel:
                result = await extractor.extract_page(raw_bytes, kind_hint=kind_hint)
            return result
        except asyncio.CancelledError:
            page_status = "error"
            http_code = 499
            err_type = "CancelledError"
            raise
        except UnidentifiedImageError:
            page_status = "error"
            http_code = 400
            err_type = "UnidentifiedImageError"
            raise HTTPException(status_code=400, detail="Unsupported or corrupt image") from None
        except httpx.TimeoutException:
            page_status = "error"
            http_code = 504
            err_type = "TimeoutException"
            raise HTTPException(status_code=504, detail="Local Ollama timed out") from None
        except httpx.HTTPError:
            page_status = "error"
            http_code = 502
            err_type = "OllamaHTTPError"
            raise HTTPException(status_code=502, detail="Local Ollama request failed") from None
        except HTTPException as exc:
            page_status = "error"
            http_code = exc.status_code
            err_type = type(exc).__name__
            raise
        except Exception as exc:
            page_status = "error"
            http_code = 500
            err_type = type(exc).__name__
            raise HTTPException(
                status_code=500, detail=f"Internal worker error ({err_type})"
            ) from None
        finally:
            in_flight_pages = max(0, in_flight_pages - 1)
            cls_info = result.get("classification") if isinstance(result, dict) else None
            conf = cls_info.get("confidence") if isinstance(cls_info, dict) else None
            p2 = result.get("pass2_rereads") if isinstance(result, dict) else None
            routed_model = (
                tel.models_used[-1]
                if tel.models_used
                else (
                    cfg.ollama_tr13b_model
                    if result.get("kind") == "TR-13B"
                    else cfg.ollama_vision_model
                )
            )
            logger.log_page(
                endpoint="/v1/extract-page",
                status=page_status,
                http_status=http_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                image_bytes=img_len,
                model=routed_model,
                job_id=x_job_id,
                kind=str(result.get("kind", "")),
                kind_hint=kind_hint,
                classification_confidence=conf,
                pass2_rereads=p2 if isinstance(p2, list) else None,
                ollama_calls=tel.calls,
                ollama_load_ms=tel.load_ms,
                ollama_eval_ms=tel.eval_ms,
                prompt_tokens=tel.prompt_tokens,
                eval_tokens=tel.eval_tokens,
                json_parse_failed=tel.json_parse_failed,
                error_type=err_type,
            )

    app.include_router(
        build_monitor_router(
            settings=cfg,
            started_monotonic=started_monotonic,
            get_in_flight=lambda: in_flight_pages,
            check_ollama_health=_check_ollama_health,
            get_vram_status=_get_vram_status,
        )
    )

    return app


app = create_worker_app()
