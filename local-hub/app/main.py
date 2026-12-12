"""Localhost-only (127.0.0.1:47821) FastAPI + WebSocket sync daemon (Issue #10)."""

from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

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
from pydantic import BaseModel

from shared.receipts import reconcile_stage_a_receipts
from shared.schemas import (
    GpuStatus,
    OfficerProfile,
    StageAData,
    StageBData,
)

from .config import HUB_HOST, HUB_PORT, HubConfig, resolve_ui_dist_dir
from .ingestion import IngestionPipeline, WorkerClientProtocol, recompute_case_flags
from .store import EphemeralSessionStore
from .wol import send_wol_packet

_ALLOWED_ORIGIN_PREFIXES = (
    "http://127.0.0.1",
    "http://localhost",
    "chrome-extension://",
    "extension://",
    "edge-extension://",
)


def is_trusted_origin(origin: str | None) -> bool:
    """Allow native clients (no Origin), localhost, and Chrome/Edge extensions only."""
    if not origin:
        return True
    return any(origin.startswith(prefix) for prefix in _ALLOWED_ORIGIN_PREFIXES)


class ConnectionManager:
    """Broadcasts live state mutations across Desktop Companion App and Browser Side Panel."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "payload": payload}
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)


class CasePatchRequest(BaseModel):
    display_label: str | None = None
    status: str | None = None
    stage_a: dict[str, Any] | None = None
    stage_b: dict[str, Any] | None = None


class AssignReceiptRequest(BaseModel):
    receipt_id: str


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
    wol_wait_seconds: float = 25.0,
    wol_poll_interval: float = 1.5,
    require_token: bool = False,
    render_dpi: int = 300,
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

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Immediate 24h stale-session purge on startup + periodic 30-min sweeper
        store.purge_stale_items()

        async def _periodic_sweeper() -> None:
            while True:
                await asyncio.sleep(1800)
                result = store.purge_stale_items()
                if any(result.values()):
                    await ws_manager.broadcast("queue_updated", _build_queue_payload())

        async def _server_health_monitor() -> None:
            while True:
                if pipeline.gpu_status != "waking":
                    try:
                        await pipeline.probe_worker_status(_on_gpu_status)
                    except Exception:
                        pass
                await asyncio.sleep(15)

        sweeper_task = asyncio.create_task(_periodic_sweeper())
        # Only run live background polling against a real HTTP worker (never hijack test mocks)
        health_task = (
            asyncio.create_task(_server_health_monitor()) if worker_client is None else None
        )
        try:
            yield
        finally:
            sweeper_task.cancel()
            if health_task is not None:
                health_task.cancel()

    app = FastAPI(
        title="JeffAutomation Local Hub",
        version="0.3.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(http://127\.0\.0\.1(:\d+)?|http://localhost(:\d+)?|chrome-extension://.*|edge-extension://.*)$",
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

    @app.post("/api/window/focus")
    async def focus_window() -> dict[str, bool]:
        cb = app.state.on_focus_window
        if callable(cb):
            cb()
            return {"focused": True}
        return {"focused": False}

    @app.post("/api/window/minimize")
    async def minimize_window() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "minimize_window"):
            ctrl.minimize_window()
            return {"ok": True}
        return {"ok": False}

    @app.post("/api/window/toggle-maximize")
    async def toggle_maximize_window() -> dict[str, Any]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "toggle_maximize_window"):
            maximized = bool(ctrl.toggle_maximize_window())
            return {"ok": True, "maximized": maximized}
        return {"ok": False, "maximized": False}

    @app.post("/api/window/close")
    async def close_window() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "handle_window_closing"):
            ctrl.handle_window_closing()
            return {"ok": True}
        return {"ok": False}

    @app.get("/api/window/state")
    async def get_window_state() -> dict[str, Any]:
        ctrl = app.state.window_controller
        maximized = bool(getattr(ctrl, "is_maximized", False)) if ctrl is not None else False
        return {"desktop_controls": ctrl is not None, "maximized": maximized}

    @app.post("/api/window/start-drag")
    async def start_window_drag() -> dict[str, bool]:
        ctrl = app.state.window_controller
        if ctrl is not None and hasattr(ctrl, "start_native_drag"):
            return {"ok": bool(ctrl.start_native_drag())}
        return {"ok": False}

    @app.post("/api/window/start-resize")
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
        return await call_next(request)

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

    def _build_reconciliations() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for cid, c in store.cases.items():
            if c.stage == "stage_a" and c.stage_a is not None:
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

    def _build_full_state() -> dict[str, Any]:
        return {
            **_build_queue_payload(),
            "gpu_status": pipeline.gpu_status,
            "officer_profile": store.load_officer_profile().model_dump(mode="json"),
            "hub_config": store.load_hub_config().model_dump(mode="json"),
            "portal_mappings": store.load_portal_mappings(),
            "local_token": store.local_token,
        }

    async def _on_gpu_status(new_status: GpuStatus) -> None:
        await ws_manager.broadcast("gpu_status_changed", {"gpu_status": new_status})

    async def _on_progress(case_id: str, step: str, progress: float, active: bool = True) -> None:
        await ws_manager.broadcast(
            "case_extraction_progress",
            {"case_id": case_id, "step": step, "progress": progress, "active": active},
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "host": HUB_HOST,
            "port": HUB_PORT,
            "gpu_status": pipeline.gpu_status,
            "case_count": len(store.cases),
        }

    @app.get("/api/state", dependencies=[Depends(verify_local_token)])
    async def get_state() -> dict[str, Any]:
        return _build_full_state()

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
        try:
            case = await pipeline.ingest_single_case(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_progress
            )
        finally:
            await _on_progress("upload", "Extraction complete", 1.0, active=False)
        store.active_case_id = case.case_id
        store.persist_session_state()
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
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
        try:
            result = await pipeline.ingest_bulk_batch(
                payloads, on_gpu_status=_on_gpu_status, on_progress=_on_progress
            )
        finally:
            await _on_progress("batch", "Batch extraction complete", 1.0, active=False)
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        if result["unassigned_receipts"]:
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
        case = store.cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")

        if body.display_label is not None:
            case.display_label = body.display_label

        if body.stage_a is not None and case.stage == "stage_a":
            base = case.stage_a.model_dump() if case.stage_a else {}
            merged = _deep_merge(base, body.stage_a)
            case.stage_a = StageAData.model_validate(merged)

        if body.stage_b is not None and case.stage == "stage_b":
            base = case.stage_b.model_dump() if case.stage_b else {}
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
            case.stage_b = StageBData.model_validate(merged)

        recompute_case_flags(case)
        if body.status == "submitted":
            case.status = "submitted"
        updated = store.upsert_case(case)
        dumped = updated.model_dump(mode="json")
        recon = (
            reconcile_stage_a_receipts(updated.stage_a).model_dump(mode="json")
            if updated.stage == "stage_a" and updated.stage_a is not None
            else None
        )
        await ws_manager.broadcast("case_updated", {"case": dumped, "reconciliation": recon})
        return dumped

    @app.get(
        "/api/cases/{case_id}/receipt-reconciliation",
        dependencies=[Depends(verify_local_token)],
    )
    async def get_receipt_reconciliation(case_id: str) -> dict[str, Any]:
        case = store.cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")
        if case.stage != "stage_a" or case.stage_a is None:
            raise HTTPException(status_code=400, detail="Receipt reconciliation is Stage A only")
        return reconcile_stage_a_receipts(case.stage_a).model_dump(mode="json")

    @app.get("/api/cases/{case_id}/portal-payload", dependencies=[Depends(verify_local_token)])
    async def get_portal_payload(case_id: str) -> dict[str, Any]:
        case = store.cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")
        profile = store.load_officer_profile()
        cfg = store.load_hub_config()
        return {
            "case_id": case.case_id,
            "stage": case.stage,
            "flags": [f.model_dump(mode="json") for f in case.flags],
            "pages": case.build_portal_payload(profile, date_formats=cfg.date_formats),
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
            if updated.stage == "stage_a" and updated.stage_a is not None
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
        removed = store.purge_all_session()
        await ws_manager.broadcast("session_purged", {"removed_count": removed})
        await ws_manager.broadcast("queue_updated", _build_queue_payload())
        return {"purged": True, "removed_count": removed}

    @app.get("/api/assets/{asset_path:path}")
    async def get_asset(asset_path: str) -> FileResponse:
        resolved = store.resolve_asset_path(asset_path)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        return FileResponse(resolved, media_type="image/png")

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
        return store.load_hub_config().model_dump(mode="json")

    @app.put("/api/config/hub", dependencies=[Depends(verify_local_token)])
    async def put_hub_config(cfg: HubConfig) -> dict[str, Any]:
        prev = store.load_hub_config()
        saved = store.save_hub_config(cfg).model_dump(mode="json")
        await ws_manager.broadcast("hub_config_updated", {"hub_config": saved})
        if (
            prev.worker_url != cfg.worker_url
            or prev.worker_auth_token != cfg.worker_auth_token
        ):
            await pipeline.probe_worker_status(_on_gpu_status)
        return saved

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

        await ws_manager.connect(websocket)
        try:
            await websocket.send_json({"type": "state_snapshot", "payload": _build_full_state()})
            while True:
                msg = await websocket.receive_json()
                if msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg.get("type") == "select_case":
                    cid = msg.get("case_id")
                    if cid in store.cases:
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
