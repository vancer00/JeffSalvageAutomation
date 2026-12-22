"""Localhost-only (127.0.0.1:47821) FastAPI + WebSocket sync daemon (Issue #10)."""

from __future__ import annotations

import asyncio
import hmac
import mimetypes
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from shared.receipts import reconcile_stage_a_receipts
from shared.schemas import (
    CaseStage,
    GpuStatus,
    OfficerProfile,
    StageAData,
    StageBData,
)
from shared.version import APP_VERSION

from .config import HUB_HOST, HUB_PORT, HubConfig, resolve_ui_dist_dir
from .ingestion import IngestionPipeline, WorkerClientProtocol, recompute_case_flags
from .store import EphemeralSessionStore
from .updater import UpdateManager, UpdateTransportProtocol
from .wol import is_configured_mac, send_wol_packet

_TRUSTED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MASKED_TOKEN_SENTINEL = "__MASKED__"
_ALLOWED_ASSET_ROOTS = frozenset({"cases", "receipts"})
_ALLOWED_ASSET_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
)
_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


def is_trusted_origin(origin: str | None) -> bool:
    """Allow native clients, exact loopback origins, and browser extensions only (#51)."""
    if not origin:
        return True
    parsed = urlparse(origin.strip())
    scheme = parsed.scheme.lower()
    if scheme in {"chrome-extension", "edge-extension", "extension"}:
        return bool(parsed.netloc)
    if scheme == "http" and parsed.hostname in _TRUSTED_LOOPBACK_HOSTS:
        return True
    return False


class ConnectionManager:
    """Broadcasts live state mutations across Desktop Companion App and Browser Side Panel."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    def register(self, ws: WebSocket) -> None:
        self._connections.add(ws)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "payload": payload}
        conns = list(self._connections)
        if not conns:
            return

        async def _send(ws: WebSocket) -> WebSocket | None:
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=2.0)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(*[_send(ws) for ws in conns], return_exceptions=True)
        for res in results:
            if isinstance(res, WebSocket):
                self._connections.discard(res)


class CasePatchRequest(BaseModel):
    display_label: str | None = None
    status: str | None = None
    stage: CaseStage | None = None
    stage_a: dict[str, Any] | None = None
    stage_b: dict[str, Any] | None = None


class MergeCaseRequest(BaseModel):
    source_case_id: str


class AssignReceiptRequest(BaseModel):
    receipt_id: str


@dataclass
class _QueuedExtractionJob:
    job_id: str
    mode: Literal["single", "batch"]
    filenames: list[str]
    file_count: int
    created_at: str
    payloads: list[tuple[str, bytes]] = field(default_factory=list)
    status: Literal["queued", "extracting"] = "queued"
    step: str = "Queued for extraction..."
    progress: float = 0.0
    generation: int = 0

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "mode": self.mode,
            "filenames": list(self.filenames),
            "file_count": self.file_count,
            "status": self.status,
            "step": self.step,
            "progress": self.progress,
            "created_at": self.created_at,
        }


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def create_hub_app(
    data_dir: Path | None = None,
    worker_client: WorkerClientProtocol | None = None,
    wol_sender: Any = send_wol_packet,
    wol_wait_seconds: float = 45.0,
    wol_poll_interval: float = 1.5,
    require_token: bool = False,
    render_dpi: int = 300,
    update_transport: UpdateTransportProtocol | None = None,
    updater_is_frozen: bool | None = None,
    updater_install_dir: Path | None = None,
) -> FastAPI:
    """Create the localhost-only Local Hub FastAPI + WebSocket application."""
    store = EphemeralSessionStore(data_dir=data_dir)
    pipeline = IngestionPipeline(
        store=store,
        worker_client=worker_client,
        wol_sender=wol_sender,
        wol_wait_seconds=wol_wait_seconds,
        wol_poll_interval=wol_poll_interval,
        dpi=render_dpi,
    )
    ws_manager = ConnectionManager()
    job_queue: asyncio.Queue[str] = asyncio.Queue()
    extraction_jobs: dict[str, _QueuedExtractionJob] = {}
    queue_worker_task: asyncio.Task[None] | None = None
    active_job_task: asyncio.Task[None] | None = None
    session_generation = 0

    def _serialize_extraction_queue() -> list[dict[str, Any]]:
        active_first = sorted(
            extraction_jobs.values(),
            key=lambda j: (0 if j.status == "extracting" else 1, j.created_at),
        )
        return [j.to_public_dict() for j in active_first]

    def _ensure_queue_worker_started() -> None:
        nonlocal queue_worker_task
        if queue_worker_task is None or queue_worker_task.done():
            queue_worker_task = asyncio.create_task(_extraction_queue_worker())

    async def _run_queued_job(job: _QueuedExtractionJob) -> None:
        job.status = "extracting"
        job.step = f"Starting extraction for {job.file_count} file(s)..."
        job.progress = 0.05
        await ws_manager.broadcast(
            "extraction_queue_updated",
            {"extraction_queue": _serialize_extraction_queue()},
        )
        await _on_progress(job.job_id, job.step, job.progress, active=True)

        async def _on_job_progress(_cid: str, step: str, progress: float) -> None:
            if job.generation != session_generation:
                return
            job.step = step
            job.progress = progress
            await _on_progress(job.job_id, step, progress, active=True)
            await ws_manager.broadcast(
                "extraction_queue_updated",
                {"extraction_queue": _serialize_extraction_queue()},
            )

        payloads = job.payloads
        job.payloads = []
        had_active_before = (
            store.active_case_id is not None and store.active_case_id in store.cases
        )

        if job.mode == "single":
            unassigned_before = set(store.unassigned_receipts.keys())
            existing_before = set(store.cases.keys())
            case = await pipeline.ingest_single_case(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_job_progress
            )
            if job.generation != session_generation:
                if case.case_id not in existing_before:
                    store.wipe_case(case.case_id)
                return
            await ws_manager.broadcast("queue_updated", _build_queue_payload())
            if set(store.unassigned_receipts.keys()) != unassigned_before:
                await ws_manager.broadcast(
                    "unassigned_receipts_updated",
                    {
                        "unassigned_receipts": [
                            r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                        ]
                    },
                )
            if not had_active_before:
                store.active_case_id = case.case_id
                store.persist_session_state()
                await ws_manager.broadcast(
                    "active_case_changed", {"active_case_id": case.case_id}
                )
            linked_existing = case.case_id in existing_before
            if linked_existing and case.stage_a is not None and case.stage_b is not None:
                done_msg = (
                    f"Grouped into {case.display_label or case.case_id} (TR-13A + B) "
                    "— ready to review."
                )
            else:
                done_msg = (
                    f"Extracted {case.display_label or case.case_id} "
                    f"({job.file_count} file(s)) — ready to review."
                )
            await ws_manager.broadcast(
                "extraction_job_completed",
                {
                    "job_id": job.job_id,
                    "mode": "single",
                    "case_ids": [case.case_id],
                    "message": done_msg,
                },
            )
        else:
            existing_before = set(store.cases.keys())
            unassigned_before = set(store.unassigned_receipts.keys())
            result = await pipeline.ingest_bulk_batch(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_job_progress
            )
            if job.generation != session_generation:
                for c in result["cases"]:
                    if c.case_id not in existing_before:
                        store.wipe_case(c.case_id)
                for r in result["unassigned_receipts"]:
                    store.wipe_receipt(r.receipt_id)
                return
            await ws_manager.broadcast("queue_updated", _build_queue_payload())
            if (
                result["unassigned_receipts"]
                or result.get("auto_attached_receipts", 0) > 0
                or set(store.unassigned_receipts.keys()) != unassigned_before
            ):
                await ws_manager.broadcast(
                    "unassigned_receipts_updated",
                    {
                        "unassigned_receipts": [
                            r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                        ]
                    },
                )
            if not had_active_before and result["cases"]:
                first_id = result["cases"][0].case_id
                store.active_case_id = first_id
                store.persist_session_state()
                await ws_manager.broadcast("active_case_changed", {"active_case_id": first_id})
            extras: list[str] = []
            if result.get("linked_existing_count", 0):
                extras.append(f"{result['linked_existing_count']} linked A+B")
            if result.get("auto_attached_receipts", 0):
                extras.append(f"{result['auto_attached_receipts']} receipt(s) auto-attached")
            extras_str = f" ({', '.join(extras)})" if extras else ""
            await ws_manager.broadcast(
                "extraction_job_completed",
                {
                    "job_id": job.job_id,
                    "mode": "batch",
                    "case_ids": [c.case_id for c in result["cases"]],
                    "message": (
                        f"Batch complete: {len(result['cases'])} vehicle case(s){extras_str}, "
                        f"{len(result['unassigned_receipts'])} unassigned receipt(s)."
                    ),
                },
            )

    async def _extraction_queue_worker() -> None:
        nonlocal active_job_task
        while True:
            job_id = await job_queue.get()
            try:
                job = extraction_jobs.get(job_id)
                if job is None or job.generation != session_generation:
                    continue
                active_job_task = asyncio.create_task(_run_queued_job(job))
                try:
                    await active_job_task
                except asyncio.CancelledError:
                    if job.generation == session_generation:
                        raise
                except Exception as exc:
                    if job.generation == session_generation:
                        await ws_manager.broadcast(
                            "extraction_job_failed",
                            {
                                "job_id": job.job_id,
                                "error": (
                                    f"Extraction failed ({', '.join(job.filenames[:2])}): {exc}"
                                ),
                            },
                        )
                finally:
                    active_job_task = None
                    job.payloads = []
                    extraction_jobs.pop(job_id, None)
                    await ws_manager.broadcast(
                        "extraction_queue_updated",
                        {"extraction_queue": _serialize_extraction_queue()},
                    )
                    if not extraction_jobs:
                        await _on_progress(job_id, "Extraction complete", 1.0, active=False)
            finally:
                job_queue.task_done()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        _ensure_queue_worker_started()

        async def _initial_stale_purge() -> None:
            try:
                result = await asyncio.to_thread(store.purge_stale_items)
                if any(result.values()):
                    await ws_manager.broadcast("queue_updated", _build_queue_payload())
            except Exception:
                pass

        async def _periodic_sweeper() -> None:
            while True:
                await asyncio.sleep(1800)
                try:
                    result = await asyncio.to_thread(store.purge_stale_items)
                    if any(result.values()):
                        await ws_manager.broadcast("queue_updated", _build_queue_payload())
                except Exception:
                    continue

        async def _server_health_monitor() -> None:
            startup_wake_attempted = False
            while True:
                if pipeline.gpu_status != "waking":
                    try:
                        online = await pipeline.probe_worker_status(_on_gpu_status)
                        if not online and not startup_wake_attempted:
                            startup_wake_attempted = True
                            if is_configured_mac(store.load_hub_config().worker_mac_address):
                                asyncio.create_task(pipeline.wake_worker(_on_gpu_status))
                        elif online:
                            startup_wake_attempted = True
                    except Exception:
                        pass
                await asyncio.sleep(15)

        initial_purge_task = asyncio.create_task(_initial_stale_purge())
        sweeper_task = asyncio.create_task(_periodic_sweeper())
        # Only run live background polling against a real HTTP worker (never hijack test mocks)
        health_task = (
            asyncio.create_task(_server_health_monitor()) if worker_client is None else None
        )

        async def _periodic_update_checker() -> None:
            await asyncio.sleep(5)
            while True:
                if not extraction_jobs:
                    try:
                        await updater.check_for_updates(force=False, min_interval_seconds=600)
                    except Exception:
                        pass
                await asyncio.sleep(600)

        update_task = (
            asyncio.create_task(_periodic_update_checker()) if worker_client is None else None
        )
        try:
            yield
        finally:
            initial_purge_task.cancel()
            sweeper_task.cancel()
            if health_task is not None:
                health_task.cancel()
            if update_task is not None:
                update_task.cancel()
            if queue_worker_task is not None:
                queue_worker_task.cancel()
            await pipeline.aclose()

    app = FastAPI(
        title="JeffAutomation Local Hub",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^(http://127\.0\.0\.1(:\d+)?|http://localhost(:\d+)?"
            r"|chrome-extension://.+|edge-extension://.+|extension://.+)$"
        ),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Expose internal services for tests & desktop launcher
    app.state.store = store
    app.state.pipeline = pipeline
    app.state.ws_manager = ws_manager
    app.state.on_focus_window = None
    app.state.window_controller = None
    app.state.on_update_exit = None

    async def _on_update_status(status_payload: dict[str, Any]) -> None:
        await ws_manager.broadcast("update_status_changed", {"update_status": status_payload})

    updater = UpdateManager(
        store=store,
        on_status_changed=_on_update_status,
        has_active_extractions=lambda: bool(extraction_jobs),
        get_exit_callback=lambda: app.state.on_update_exit,
        transport=update_transport,
        is_frozen=updater_is_frozen,
        install_dir=updater_install_dir,
    )
    app.state.updater = updater

    def _cancel_active_jobs_sync() -> None:
        nonlocal session_generation
        session_generation += 1
        for jid in list(extraction_jobs.keys()):
            extraction_jobs[jid].payloads = []
            if extraction_jobs[jid].status == "queued":
                extraction_jobs.pop(jid, None)
        if active_job_task is not None and not active_job_task.done():
            try:
                active_job_task.get_loop().call_soon_threadsafe(active_job_task.cancel)
            except Exception:
                pass

    def verify_local_token(
        x_hub_token: str | None = Header(default=None),
        token: str | None = Query(default=None),
    ) -> None:
        if not require_token:
            return
        provided = x_hub_token or token or ""
        if not hmac.compare_digest(provided, store.local_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-Hub-Token",
            )

    app.state.cancel_active_jobs = _cancel_active_jobs_sync

    @app.post("/api/window/focus")
    async def focus_window() -> dict[str, bool]:
        cb = app.state.on_focus_window
        if callable(cb):
            cb()
            return {"focused": True}
        return {"focused": False}

    @app.post("/api/window/minimize", dependencies=[Depends(verify_local_token)])
    async def minimize_window() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "minimize_window"):
            ctrl.minimize_window()
            return {"ok": True}
        return {"ok": False}

    @app.post("/api/window/toggle-maximize", dependencies=[Depends(verify_local_token)])
    async def toggle_maximize_window() -> dict[str, Any]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "toggle_maximize_window"):
            maximized = bool(ctrl.toggle_maximize_window())
            return {"ok": True, "maximized": maximized}
        return {"ok": False, "maximized": False}

    @app.post("/api/window/close", dependencies=[Depends(verify_local_token)])
    async def close_window() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "handle_window_closing"):
            ctrl.handle_window_closing()
            return {"ok": True}
        return {"ok": False}

    @app.get("/api/window/state", dependencies=[Depends(verify_local_token)])
    async def get_window_state() -> dict[str, Any]:
        ctrl = app.state.window_controller
        maximized = bool(getattr(ctrl, "is_maximized", False)) if ctrl is not None else False
        return {"desktop_controls": ctrl is not None, "maximized": maximized}

    @app.post("/api/window/start-drag", dependencies=[Depends(verify_local_token)])
    async def start_window_drag() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "start_native_drag"):
            return {"ok": bool(ctrl.start_native_drag())}
        return {"ok": False}

    @app.post("/api/window/start-resize", dependencies=[Depends(verify_local_token)])
    async def start_window_resize(edge: str = Query(default="se")) -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "start_native_resize"):
            return {"ok": bool(ctrl.start_native_resize(edge))}
        return {"ok": False}

    @app.middleware("http")
    async def enforce_origin_guard(request: Request, call_next: Any) -> Any:
        origin = request.headers.get("origin")
        if not is_trusted_origin(origin):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Untrusted Origin blocked by Local Hub"},
            )
        # Require custom header on browser-originated mutations to force CORS preflight (CSRF guard)
        if (
            origin
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and request.headers.get("x-jeff-client") != "1"
        ):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Missing X-Jeff-Client header on browser mutation"},
            )
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            for k, v in _NO_STORE_HEADERS.items():
                response.headers[k] = v
        return response

    def _build_reconciliations() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for cid, c in store.cases.items():
            if c.stage_a is not None:
                out[cid] = reconcile_stage_a_receipts(c.stage_a).model_dump(mode="json")
        return out

    def _build_queue_payload() -> dict[str, Any]:
        return {
            "active_case_id": store.active_case_id,
            "cases": [c.model_dump(mode="json") for c in store.cases.values()],
            "unassigned_receipts": [
                r.model_dump(mode="json") for r in store.unassigned_receipts.values()
            ],
            "reconciliations": _build_reconciliations(),
        }

    def _public_hub_config(cfg: HubConfig | None = None) -> dict[str, Any]:
        c = cfg if cfg is not None else store.load_hub_config()
        dumped = c.model_dump(mode="json")
        if dumped.get("worker_auth_token"):
            dumped["worker_auth_token"] = _MASKED_TOKEN_SENTINEL
        return dumped

    def _build_full_state(*, include_local_token: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            **_build_queue_payload(),
            "app_version": APP_VERSION,
            "update_status": updater.status.to_dict(),
            "extraction_queue": _serialize_extraction_queue(),
            "gpu_status": pipeline.gpu_status,
            "officer_profile": store.load_officer_profile().model_dump(mode="json"),
            "hub_config": _public_hub_config(),
            "portal_mappings": store.load_portal_mappings(),
        }
        if include_local_token:
            payload["local_token"] = store.local_token
        return payload

    async def _on_gpu_status(new_status: GpuStatus) -> None:
        await ws_manager.broadcast("gpu_status_changed", {"gpu_status": new_status})
        if new_status == "ready" and worker_client is None and not extraction_jobs:
            asyncio.create_task(updater.check_for_updates(force=False, min_interval_seconds=60))

    async def _on_progress(case_id: str, step: str, progress: float, active: bool = True) -> None:
        await ws_manager.broadcast(
            "case_extraction_progress",
            {"case_id": case_id, "step": step, "progress": progress, "active": active},
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app_version": APP_VERSION,
            "host": HUB_HOST,
            "port": HUB_PORT,
            "gpu_status": pipeline.gpu_status,
            "case_count": len(store.cases),
        }

    @app.post("/api/worker/wake", dependencies=[Depends(verify_local_token)])
    async def wake_worker_endpoint() -> dict[str, Any]:
        return await pipeline.wake_worker(on_gpu_status=_on_gpu_status)

    @app.get("/api/updates/status", dependencies=[Depends(verify_local_token)])
    async def get_update_status() -> dict[str, Any]:
        return updater.status.to_dict()

    @app.post("/api/updates/check", dependencies=[Depends(verify_local_token)])
    async def check_for_updates() -> dict[str, Any]:
        return await updater.check_for_updates(force=True)

    @app.post("/api/updates/apply", dependencies=[Depends(verify_local_token)])
    async def apply_update() -> dict[str, Any]:
        try:
            return await updater.apply_update()
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Update failed: {exc}"
            ) from None

    @app.post("/api/updates/ack-notice", dependencies=[Depends(verify_local_token)])
    async def ack_update_notice() -> dict[str, Any]:
        return await updater.ack_notices()

    @app.get("/api/state", dependencies=[Depends(verify_local_token)])
    async def get_state() -> dict[str, Any]:
        return _build_full_state(include_local_token=require_token)

    async def _enqueue_files(
        files: list[UploadFile], mode: Literal["single", "batch"]
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")
        payloads: list[tuple[str, bytes]] = []
        filenames: list[str] = []
        for f in files:
            data = await f.read()
            if data:
                name = Path(f.filename or "document.pdf").name
                payloads.append((name, data))
                filenames.append(name)
        if not payloads:
            raise HTTPException(status_code=400, detail="All uploaded files were empty")

        _ensure_queue_worker_started()
        job = _QueuedExtractionJob(
            job_id=f"job-{uuid.uuid4().hex[:8]}",
            mode=mode,
            filenames=filenames,
            file_count=len(payloads),
            payloads=payloads,
            created_at=datetime.now(UTC).isoformat(),
            generation=session_generation,
        )
        extraction_jobs[job.job_id] = job
        await job_queue.put(job.job_id)
        queue_snap = _serialize_extraction_queue()
        await ws_manager.broadcast(
            "extraction_queue_updated", {"extraction_queue": queue_snap}
        )
        return {"job": job.to_public_dict(), "extraction_queue": queue_snap}

    @app.post(
        "/api/cases/enqueue",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_local_token)],
    )
    async def enqueue_single_case(
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        return await _enqueue_files(files, mode="single")

    @app.post(
        "/api/batch/enqueue",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_local_token)],
    )
    async def enqueue_bulk_batch(
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        return await _enqueue_files(files, mode="batch")

    @app.get("/api/extraction-queue", dependencies=[Depends(verify_local_token)])
    async def get_extraction_queue() -> dict[str, Any]:
        return {"extraction_queue": _serialize_extraction_queue()}

    @app.delete("/api/extraction-queue/{job_id}", dependencies=[Depends(verify_local_token)])
    async def cancel_queued_job(job_id: str) -> dict[str, Any]:
        job = extraction_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Queued job not found")
        if job.status != "queued":
            raise HTTPException(
                status_code=409,
                detail="Cannot cancel a job that is already extracting",
            )
        job.payloads = []
        extraction_jobs.pop(job_id, None)
        queue_snap = _serialize_extraction_queue()
        await ws_manager.broadcast(
            "extraction_queue_updated", {"extraction_queue": queue_snap}
        )
        return {"cancelled": job_id, "extraction_queue": queue_snap}

    @app.post("/api/cases/upload", dependencies=[Depends(verify_local_token)])
    async def upload_single_case(
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")
        payloads: list[tuple[str, bytes]] = []
        for f in files:
            data = await f.read()
            if data:
                payloads.append((f.filename or "document.pdf", data))
        if not payloads:
            raise HTTPException(status_code=400, detail="All uploaded files were empty")

        await _on_progress(
            "upload", f"Starting extraction for {len(payloads)} file(s)...", 0.05
        )
        unassigned_before = set(store.unassigned_receipts.keys())
        try:
            case = await pipeline.ingest_single_case(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_progress
            )
        finally:
            await _on_progress("upload", "Extraction complete", 1.0, active=False)
        store.active_case_id = case.case_id
        store.persist_session_state()
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        if set(store.unassigned_receipts.keys()) != unassigned_before:
            await ws_manager.broadcast(
                "unassigned_receipts_updated",
                {
                    "unassigned_receipts": [
                        r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                    ]
                },
            )
        await ws_manager.broadcast("active_case_changed", {"active_case_id": case.case_id})
        return case.model_dump(mode="json")

    @app.post("/api/batch/upload", dependencies=[Depends(verify_local_token)])
    async def upload_bulk_batch(
        files: Annotated[list[UploadFile], File()],
    ) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")
        payloads: list[tuple[str, bytes]] = []
        for f in files:
            data = await f.read()
            if data:
                payloads.append((f.filename or "document.pdf", data))
        await _on_progress(
            "batch", f"Starting batch extraction for {len(payloads)} file(s)...", 0.05
        )
        unassigned_before = set(store.unassigned_receipts.keys())
        try:
            result = await pipeline.ingest_bulk_batch(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_progress
            )
        finally:
            await _on_progress("batch", "Batch extraction complete", 1.0, active=False)
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        if (
            result["unassigned_receipts"]
            or result.get("auto_attached_receipts", 0) > 0
            or set(store.unassigned_receipts.keys()) != unassigned_before
        ):
            await ws_manager.broadcast(
                "unassigned_receipts_updated",
                {
                    "unassigned_receipts": [
                        r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                    ]
                },
            )
        return {
            "cases": [c.model_dump(mode="json") for c in result["cases"]],
            "unassigned_receipts": [
                r.model_dump(mode="json") for r in result["unassigned_receipts"]
            ],
            "auto_attached_receipts": result.get("auto_attached_receipts", 0),
            "linked_existing_count": result.get("linked_existing_count", 0),
            "manual_fallback": result["manual_fallback"],
        }

    @app.post("/api/cases/{case_id}/select", dependencies=[Depends(verify_local_token)])
    async def select_case(case_id: str) -> dict[str, Any]:
        if case_id not in store.cases:
            raise HTTPException(status_code=404, detail="Case not found")
        store.active_case_id = case_id
        store.persist_session_state()
        await ws_manager.broadcast("active_case_changed", {"active_case_id": case_id})
        return {"active_case_id": case_id}

    @app.patch("/api/cases/{case_id}", dependencies=[Depends(verify_local_token)])
    async def patch_case(case_id: str, body: CasePatchRequest) -> dict[str, Any]:
        existing = store.cases.get(case_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Case not found")

        # Validate into an isolated deep copy so invalid patches never mutate store.cases (#56)
        candidate = existing.model_copy(deep=True)
        if body.display_label is not None:
            candidate.display_label = body.display_label
        if body.stage is not None:
            if (body.stage == "stage_a" and candidate.stage_a is not None) or (
                body.stage == "stage_b" and candidate.stage_b is not None
            ):
                candidate.stage = body.stage

        try:
            if body.stage_a is not None and candidate.stage_a is not None:
                base = candidate.stage_a.model_dump()
                merged = _deep_merge(base, body.stage_a)
                if "applicant_dln" in body.stage_a and "mi_dln" not in body.stage_a:
                    merged.pop("mi_dln", None)
                candidate.stage_a = StageAData.model_validate(merged)

            if body.stage_b is not None and candidate.stage_b is not None:
                base = candidate.stage_b.model_dump()
                merged = _deep_merge(base, body.stage_b)
                # Keep inverted Public VIN checkbox synced when one side is patched
                if "has_public_vin_plate" in body.stage_b and (
                    "public_vin_plate_missing_checked" not in body.stage_b
                ):
                    merged["public_vin_plate_missing_checked"] = not bool(
                        body.stage_b["has_public_vin_plate"]
                    )
                elif "public_vin_plate_missing_checked" in body.stage_b and (
                    "has_public_vin_plate" not in body.stage_b
                ):
                    merged["has_public_vin_plate"] = not bool(
                        body.stage_b["public_vin_plate_missing_checked"]
                    )
                candidate.stage_b = StageBData.model_validate(merged)
        except ValidationError as exc:
            safe_errors = [
                {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": e.get("type")}
                for e in exc.errors()
            ]
            raise HTTPException(status_code=422, detail=safe_errors) from None

        recompute_case_flags(candidate)
        if body.status == "submitted":
            candidate.status = "submitted"
        updated = store.upsert_case(candidate)
        dumped = updated.model_dump(mode="json")
        recon = (
            reconcile_stage_a_receipts(updated.stage_a).model_dump(mode="json")
            if updated.stage_a is not None
            else None
        )
        await ws_manager.broadcast("case_updated", {"case": dumped, "reconciliation": recon})
        return dumped

    @app.post("/api/cases/{case_id}/merge", dependencies=[Depends(verify_local_token)])
    async def merge_cases_endpoint(case_id: str, body: MergeCaseRequest) -> dict[str, Any]:
        unassigned_before = set(store.unassigned_receipts.keys())
        try:
            merged = pipeline.merge_cases(case_id, body.source_case_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        store.active_case_id = merged.case_id
        store.persist_session_state()
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        await ws_manager.broadcast("active_case_changed", {"active_case_id": merged.case_id})
        if set(store.unassigned_receipts.keys()) != unassigned_before:
            await ws_manager.broadcast(
                "unassigned_receipts_updated",
                {
                    "unassigned_receipts": [
                        r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                    ]
                },
            )
        return merged.model_dump(mode="json")

    @app.get(
        "/api/cases/{case_id}/receipt-reconciliation",
        dependencies=[Depends(verify_local_token)],
    )
    async def get_receipt_reconciliation(case_id: str) -> dict[str, Any]:
        case = store.cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")
        if case.stage_a is None:
            raise HTTPException(
                status_code=400, detail="Receipt reconciliation requires Stage A (TR-13A)"
            )
        return reconcile_stage_a_receipts(case.stage_a).model_dump(mode="json")

    @app.get("/api/cases/{case_id}/portal-payload", dependencies=[Depends(verify_local_token)])
    async def get_portal_payload(
        case_id: str,
        stage: Annotated[CaseStage | None, Query()] = None,
    ) -> dict[str, Any]:
        case = store.cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")
        profile = store.load_officer_profile()
        cfg = store.load_hub_config()
        # Keep canonical ISO dates in payload; content.js handles per-field/input formatting (#57)
        iso_date_formats = {
            k: "YYYY-MM-DD"
            for k in (
                "records_inspection_date",
                "physical_inspection_date",
                "lein_ncic_check_date",
            )
        }
        return {
            "case_id": case.case_id,
            "stage": stage or case.stage,
            "available_stages": [
                s
                for s, present in (
                    ("stage_a", case.stage_a is not None),
                    ("stage_b", case.stage_b is not None),
                )
                if present
            ],
            "flags": [f.model_dump(mode="json") for f in case.flags],
            "date_formats": cfg.date_formats,
            "pages": case.build_portal_payload(
                profile,
                date_formats=iso_date_formats,  # type: ignore[arg-type]
                stage=stage,
            ),
        }

    @app.post("/api/cases/{case_id}/assign-receipt", dependencies=[Depends(verify_local_token)])
    async def assign_receipt(case_id: str, body: AssignReceiptRequest) -> dict[str, Any]:
        try:
            updated = pipeline.assign_receipt_to_case(body.receipt_id, case_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        dumped = updated.model_dump(mode="json")
        recon = (
            reconcile_stage_a_receipts(updated.stage_a).model_dump(mode="json")
            if updated.stage_a is not None
            else None
        )
        await ws_manager.broadcast("case_updated", {"case": dumped, "reconciliation": recon})
        await ws_manager.broadcast(
            "unassigned_receipts_updated",
            {
                "unassigned_receipts": [
                    r.model_dump(mode="json") for r in store.unassigned_receipts.values()
                ]
            },
        )
        return dumped

    @app.delete("/api/cases/{case_id}", dependencies=[Depends(verify_local_token)])
    async def delete_case(case_id: str) -> dict[str, Any]:
        if not store.wipe_case(case_id):
            raise HTTPException(status_code=404, detail="Case not found")
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        return {"wiped": case_id}

    @app.post("/api/session/purge", dependencies=[Depends(verify_local_token)])
    async def purge_session() -> dict[str, Any]:
        nonlocal session_generation, active_job_task
        session_generation += 1
        for jid in list(extraction_jobs.keys()):
            extraction_jobs[jid].payloads = []
            if extraction_jobs[jid].status == "queued":
                extraction_jobs.pop(jid, None)
        if active_job_task is not None and not active_job_task.done():
            active_job_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(active_job_task), timeout=2.0)
            except (asyncio.CancelledError, TimeoutError, Exception):
                pass
        removed = await asyncio.to_thread(store.purge_all_session)
        await ws_manager.broadcast(
            "extraction_queue_updated",
            {"extraction_queue": _serialize_extraction_queue()},
        )
        await ws_manager.broadcast("session_purged", {"removed_count": removed})
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        return {"purged": True, "removed_count": removed}

    @app.get("/api/assets/{asset_path:path}", dependencies=[Depends(verify_local_token)])
    async def get_asset(asset_path: str) -> FileResponse:
        parts = Path(asset_path).parts
        if (
            not parts
            or parts[0] not in _ALLOWED_ASSET_ROOTS
            or Path(asset_path).suffix.lower() not in _ALLOWED_ASSET_SUFFIXES
        ):
            raise HTTPException(status_code=404, detail="Asset not found")
        resolved = store.resolve_asset_path(asset_path)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        media_type, _ = mimetypes.guess_type(resolved.name)
        return FileResponse(
            resolved,
            media_type=media_type or "application/octet-stream",
            headers=_NO_STORE_HEADERS,
        )

    @app.get("/api/config/officer-profile", dependencies=[Depends(verify_local_token)])
    async def get_officer_profile() -> dict[str, Any]:
        return store.load_officer_profile().model_dump(mode="json")

    @app.put("/api/config/officer-profile", dependencies=[Depends(verify_local_token)])
    async def put_officer_profile(profile: OfficerProfile) -> dict[str, Any]:
        saved = store.save_officer_profile(profile).model_dump(mode="json")
        await ws_manager.broadcast("profile_updated", {"officer_profile": saved})
        return saved

    @app.get("/api/config/hub", dependencies=[Depends(verify_local_token)])
    async def get_hub_config() -> dict[str, Any]:
        return _public_hub_config()

    @app.put("/api/config/hub", dependencies=[Depends(verify_local_token)])
    async def put_hub_config(cfg: HubConfig) -> dict[str, Any]:
        prev = store.load_hub_config()
        effective = cfg
        if cfg.worker_auth_token == _MASKED_TOKEN_SENTINEL:
            effective = cfg.model_copy(update={"worker_auth_token": prev.worker_auth_token})
        saved_model = store.save_hub_config(effective)
        saved_public = _public_hub_config(saved_model)
        await ws_manager.broadcast("hub_config_updated", {"hub_config": saved_public})
        if (
            prev.worker_url != effective.worker_url
            or prev.worker_auth_token != effective.worker_auth_token
        ):
            await pipeline.probe_worker_status(_on_gpu_status)
        return saved_public

    @app.get("/api/config/portal-mappings", dependencies=[Depends(verify_local_token)])
    async def get_portal_mappings() -> dict[str, Any]:
        return store.load_portal_mappings()

    @app.put("/api/config/portal-mappings", dependencies=[Depends(verify_local_token)])
    async def put_portal_mappings(mappings: dict[str, Any]) -> dict[str, Any]:
        saved = store.save_portal_mappings(mappings)
        await ws_manager.broadcast("mappings_updated", {"portal_mappings": saved})
        return saved

    @app.websocket("/ws")
    async def websocket_sync(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if not is_trusted_origin(origin):
            await websocket.close(code=1008)
            return
        if require_token:
            tok = websocket.query_params.get("token", "")
            if not hmac.compare_digest(tok, store.local_token):
                await websocket.close(code=1008)
                return

        await websocket.accept()
        try:
            # Send initial snapshot BEFORE registering so concurrent broadcasts never race ahead
            await websocket.send_json({"type": "state_snapshot", "payload": _build_full_state()})
            ws_manager.register(websocket)
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg.get("type") == "select_case":
                    cid = msg.get("case_id")
                    if isinstance(cid, str) and cid in store.cases:
                        store.active_case_id = cid
                        store.persist_session_state()
                        await ws_manager.broadcast("active_case_changed", {"active_case_id": cid})
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception:
            ws_manager.disconnect(websocket)

    # Mount compiled offline React UI when built (used by Desktop Companion App)
    ui_dist = resolve_ui_dist_dir()
    if ui_dist.exists():
        app.mount("/", StaticFiles(directory=str(ui_dist), html=True), name="ui")

    return app


_default_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_hub_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
