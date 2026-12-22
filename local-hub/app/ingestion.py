"""Multi-PDF ingestion, PyMuPDF 300 DPI RGB rendering, auto-grouping & WoL client (Issue #9)."""

from __future__ import annotations

import asyncio
import inspect
import io
import math
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

import httpx
from PIL import Image, ImageOps, ImageSequence

from shared.dates import parse_us_date
from shared.schemas import (
    AddressData,
    DocumentArtifact,
    DocumentKind,
    FieldCropMeta,
    GpuStatus,
    InspectionCase,
    MajorComponentPartRow,
    MechanicCertification,
    PartsLabelingItem,
    ReceiptPartItem,
    StageAData,
    StageBData,
    UnassignedReceipt,
    ValidationFlag,
)
from shared.vin import cross_check_tr13a_vins, cross_check_tr13b_vins, normalize_vin, validate_vin

from .store import EphemeralSessionStore
from .wol import is_configured_mac, resolve_wol_targets, send_wol_packet

GpuStatusCallback = Callable[[GpuStatus], Awaitable[None]]
ProgressCallback = Callable[[str, str, float], Awaitable[None]]


class WorkerClientProtocol(Protocol):
    """Protocol for talking to the LAN 4080 inference worker."""

    async def check_health(self) -> bool: ...
    async def extract_page(
        self, png_bytes: bytes, kind_hint: DocumentKind | None = None
    ) -> dict[str, Any]: ...


def render_pdf_pages_with_text(
    file_bytes: bytes, filename: str = "", dpi: int = 300
) -> list[tuple[Image.Image, list[dict[str, Any]]]]:
    """Render PDF pages in RGB AND extract normalized embedded text lines in one pass (#29)."""
    lower = (filename or "").lower()
    if lower.endswith((".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")) or not (
        file_bytes[:4] == b"%PDF"
    ):
        with Image.open(io.BytesIO(file_bytes)) as opened:
            frames: list[tuple[Image.Image, list[dict[str, Any]]]] = []
            for frame in ImageSequence.Iterator(opened):
                transposed = ImageOps.exif_transpose(frame)
                frames.append((transposed.convert("RGB"), []))
            return frames or [(opened.convert("RGB"), [])]

    import pymupdf

    pages_out: list[tuple[Image.Image, list[dict[str, Any]]]] = []
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            w_pt = max(1.0, float(page.rect.width))
            h_pt = max(1.0, float(page.rect.height))
            text_lines: list[dict[str, Any]] = []
            try:
                for block in page.get_text("dict").get("blocks", []):
                    for ln in block.get("lines", []):
                        txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                        if txt and "bbox" in ln:
                            x0, y0, x1, y1 = ln["bbox"]
                            text_lines.append(
                                {
                                    "text": txt,
                                    "bbox": (x0 / w_pt, y0 / h_pt, x1 / w_pt, y1 / h_pt),
                                }
                            )
            except Exception:
                text_lines = []
            pages_out.append((img, text_lines))
    return pages_out


def render_pdf_pages_rgb(
    file_bytes: bytes, filename: str = "", dpi: int = 300
) -> list[Image.Image]:
    """Render PDF (via PyMuPDF in full RGB color) or open image bytes directly."""
    return [img for img, _ in render_pdf_pages_with_text(file_bytes, filename=filename, dpi=dpi)]


def encode_vlm_image_bytes(
    image: Image.Image, max_dim: int = 1600, quality: int = 88
) -> bytes:
    """Resize/encode page into compact RGB JPEG for fast LAN VLM inference (#45)."""
    rgb = image.convert("RGB")
    if max_dim > 0 and max(rgb.size) > max_dim:
        scale = max_dim / float(max(rgb.size))
        new_size = (
            max(1, int(round(rgb.width * scale))),
            max(1, int(round(rgb.height * scale))),
        )
        rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def detect_kind_from_text_layer(text_lines: list[dict[str, Any]]) -> DocumentKind | None:
    """Deterministically detect TR-13A/TR-13B page kind from PyMuPDF embedded text (#45)."""
    if not text_lines:
        return None
    joined = " ".join(str(ln.get("text", "") or "") for ln in text_lines).lower()
    if "salvage recertification" in joined and (
        "submit this copy with title application" in joined
        or "police officer certification" in joined
        or "vehicle number inspection" in joined
    ):
        return "TR-13B"
    if "application for salvage vehicle inspection" in joined and (
        "owner" in joined or "part 1" in joined
    ):
        return "TR-13A_P1"
    if (
        ("part 3 continued" in joined or "major component part" in joined)
        and ("date acquired" in joined or "source and address" in joined)
    ):
        return "TR-13A_P2"
    if (
        "part 4:" in joined or "mechanic certification of salvage vehicle repairs" in joined
    ) and (
        "mechanic printed name" in joined
        or "certificate number" in joined
        or "facility" in joined
        or "page 3 of 3" in joined
    ):
        return "TR-13A_P3"
    return None


class HttpWorkerClient:
    """HTTP client communicating with the same-LAN 4080 FastAPI worker."""

    def __init__(self, store: EphemeralSessionStore) -> None:
        self._store = store
        self._client: httpx.AsyncClient | None = None
        self._consecutive_failures = 0

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=120.0, trust_env=False)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _record_probe_failure(self) -> None:
        self._consecutive_failures += 1
        # Recycle pooled sockets after repeated failures so stale Wi-Fi/NAT links reset (#82)
        if self._consecutive_failures >= 2:
            await self.aclose()
            self._consecutive_failures = 0

    async def check_health(self) -> bool:
        cfg = self._store.load_hub_config()
        url = cfg.worker_url.rstrip("/")
        if not url:
            return False
        try:
            resp = await self._get_client().get(f"{url}/health", timeout=2.5)
            ok = resp.status_code == 200 and resp.json().get("status") in {"ok", "degraded"}
            if ok:
                self._consecutive_failures = 0
                return True
            await self._record_probe_failure()
            return False
        except httpx.HTTPError:
            await self._record_probe_failure()
            return False

    async def extract_page(
        self,
        image_bytes: bytes,
        kind_hint: DocumentKind | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        cfg = self._store.load_hub_config()
        url = cfg.worker_url.rstrip("/")
        headers = {}
        if cfg.worker_auth_token:
            headers["Authorization"] = f"Bearer {cfg.worker_auth_token}"
        if job_id:
            headers["X-Job-Id"] = job_id
        data = {"kind_hint": kind_hint} if kind_hint else {}
        is_jpeg = image_bytes[:3] == b"\xff\xd8\xff"
        file_tuple = (
            ("page.jpg", image_bytes, "image/jpeg")
            if is_jpeg
            else ("page.png", image_bytes, "image/png")
        )
        try:
            resp = await self._get_client().post(
                f"{url}/v1/extract-page",
                headers=headers,
                files={"file": file_tuple},
                data=data,
            )
            resp.raise_for_status()
            self._consecutive_failures = 0
            return resp.json()
        except httpx.TransportError:
            await self.aclose()
            self._consecutive_failures = 0
            raise


def recompute_case_flags(case: InspectionCase) -> list[ValidationFlag]:
    """Deterministically compute actionable review flags for Stage A or Stage B."""
    flags: list[ValidationFlag] = []

    if case.stage == "stage_a" and case.stage_a is not None:
        a = case.stage_a
        if a.vin:
            v = validate_vin(a.vin, expected_year=a.year, expected_make=a.make)
            if v.check_digit_valid is False:
                flags.append(
                    ValidationFlag(
                        field="vin",
                        severity="error",
                        message=v.warnings[0] if v.warnings else "VIN check digit failed",
                        suggestions=[c.vin for c in v.repair_candidates],
                    )
                )
            elif v.warnings:
                flags.append(
                    ValidationFlag(
                        field="vin",
                        severity="warning",
                        message="; ".join(v.warnings),
                    )
                )
        if a.vin and a.mechanic_page3_vin:
            xc = cross_check_tr13a_vins(a.vin, a.mechanic_page3_vin, a.year, a.make)
            a.vin_cross_check_match = xc.all_match
            for mismatch in xc.mismatches:
                flags.append(
                    ValidationFlag(field="vin", severity="error", message=mismatch)
                )
        else:
            a.vin_cross_check_match = None
        # Title State (#25) and blank Owner Phone (Rev. 08/26) intentionally stay unflagged.

    elif case.stage == "stage_b" and case.stage_b is not None:
        b = case.stage_b
        if not b.control_number:
            flags.append(
                ValidationFlag(
                    field="control_number",
                    severity="warning",
                    message="Top-right red Control Number missing — verify crop",
                )
            )
        if b.public_vin:
            v = validate_vin(b.public_vin)
            if v.check_digit_valid is False:
                flags.append(
                    ValidationFlag(
                        field="public_vin",
                        severity="error",
                        message=v.warnings[0] if v.warnings else "Public VIN check digit failed",
                        suggestions=[c.vin for c in v.repair_candidates],
                    )
                )
            elif v.warnings:
                flags.append(
                    ValidationFlag(
                        field="public_vin",
                        severity="warning",
                        message="; ".join(v.warnings),
                    )
                )
            xc = cross_check_tr13b_vins(
                public_vin=b.public_vin,
                unibody_vin=b.unibody_secondary_vin,
                frame_vin=b.frame_secondary_vin,
                fed_cert_vin=b.federal_cert_label_vin,
            )
            for mismatch in xc.mismatches:
                flags.append(
                    ValidationFlag(field="public_vin", severity="error", message=mismatch)
                )

        for df in ("records_inspection_date", "physical_inspection_date", "lein_ncic_check_date"):
            raw_d = getattr(b, df, "")
            if raw_d:
                parsed = parse_us_date(raw_d)
                if not parsed.valid:
                    flags.append(
                        ValidationFlag(
                            field=df,
                            severity="error",
                            message=f"Invalid date '{raw_d}': {parsed.error}",
                        )
                    )

    case.flags = flags
    if case.manual_fallback:
        case.status = "manual_fallback"
    elif any(f.severity in {"error", "warning"} and not f.resolved for f in flags):
        case.status = "needs_review"
    else:
        case.status = "ready"
    return flags


def _as_str(val: Any) -> str:
    if val is None or isinstance(val, (bool, list, dict)):
        return ""
    return str(val).strip()


def _parse_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val) if math.isfinite(float(val)) else default
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in {"true", "yes", "y", "1", "checked", "x", "on", "pass", "passed"}:
            return True
        if norm in {
            "false",
            "no",
            "n",
            "0",
            "unchecked",
            "off",
            "fail",
            "failed",
            "",
            "null",
            "none",
        }:
            return False
    return default


def _parse_optional_bool(val: Any) -> bool | None:
    if val is None or isinstance(val, (list, dict)):
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val) if math.isfinite(float(val)) else None
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in {"", "null", "none", "n/a", "na", "unknown"}:
            return None
        if norm in {"true", "yes", "y", "1", "checked", "x", "on", "pass", "passed"}:
            return True
        if norm in {"false", "no", "n", "0", "unchecked", "off", "fail", "failed"}:
            return False
    return None


def _safe_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(round(val)) if math.isfinite(val) else None
    m = re.search(r"-?\d+(?:\.\d+)?", str(val).strip())
    if not m:
        return None
    try:
        num = float(m.group(0))
        return int(round(num)) if math.isfinite(num) else None
    except ValueError:
        return None


def _coerce_address(raw: Any) -> AddressData:
    if not isinstance(raw, dict):
        return AddressData(state="MI", state_inferred=True)
    return AddressData(
        street=_as_str(raw.get("street")),
        city=_as_str(raw.get("city")),
        state=_as_str(raw.get("state")) or "MI",
        zip_code=_as_str(raw.get("zip_code")),
        unit_type=_as_str(raw.get("unit_type")),
        unit_number=_as_str(raw.get("unit_number")),
        address_line_2=_as_str(raw.get("address_line_2")),
        state_inferred=_parse_bool(raw.get("state_inferred"), default=False),
    )


def _coerce_major_part(raw: dict[str, Any]) -> MajorComponentPartRow:
    return MajorComponentPartRow(
        part_name=_as_str(raw.get("part_name")),
        year=_as_str(raw.get("year")),
        make=_as_str(raw.get("make")),
        vin_or_id=_as_str(raw.get("vin_or_id")),
        source_and_address=_as_str(raw.get("source_and_address")),
        date_acquired=_as_str(raw.get("date_acquired")),
    )


def _coerce_mechanic(raw: dict[str, Any]) -> MechanicCertification:
    return MechanicCertification(
        printed_name=_as_str(raw.get("printed_name")),
        certificate_number=_as_str(raw.get("certificate_number")),
        expiration_date=_as_str(raw.get("expiration_date")),
        repair_facility_number=_as_str(raw.get("repair_facility_number")),
    )


def _coerce_part_labeling_item(raw: dict[str, Any]) -> PartsLabelingItem | None:
    key = re.sub(r"[^a-z0-9]+", "_", _as_str(raw.get("key")).lower()).strip("_")
    if key.startswith("part_"):
        key = key[5:]
    if not key:
        return None
    label = _as_str(raw.get("label")) or key.replace("_", " ").title()
    return PartsLabelingItem(
        key=key,
        label=label,
        observed_number=_as_str(raw.get("observed_number")),
        source_receipt_id=_as_str(raw.get("source_receipt_id")),
    )


def _apply_safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool) or val == "":
        return default
    try:
        num = float(val)
        return max(0.0, min(1.0, num)) if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _safe_upload_name(filename: str) -> str:
    base = Path(filename or "upload.pdf").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return cleaned or "upload.pdf"


def _select_primary_kind(page_kinds: list[DocumentKind]) -> DocumentKind:
    """Choose a PDF's primary document kind across all pages (prioritizing TR-13A/B)."""
    if not page_kinds:
        return "Unknown"
    for target in ("TR-13A_P1", "TR-13A_P2", "TR-13A_P3", "TR-13B", "Vehicle_Title", "Receipt"):
        if target in page_kinds:
            return target
    return page_kinds[0]


def _guess_kind_offline(filename: str, page_index: int, total_pages: int) -> DocumentKind:
    lower = filename.lower()
    if "13b" in lower or "tr-13b" in lower or "recert" in lower:
        return "TR-13B"
    if "receipt" in lower or "invoice" in lower:
        return "Receipt"
    if "title" in lower:
        return "Vehicle_Title"
    if "13a" in lower or "tr-13a" in lower or total_pages == 3:
        if page_index == 0:
            return "TR-13A_P1"
        if page_index == 1:
            return "TR-13A_P2"
        if page_index == 2:
            return "TR-13A_P3"
    return "TR-13B" if total_pages == 1 else "TR-13A_P1"


class IngestionPipeline:
    """Coordinates PDF rendering, Wake-on-LAN, 4080 extraction, cropping, and auto-grouping."""

    def __init__(
        self,
        store: EphemeralSessionStore,
        worker_client: WorkerClientProtocol | None = None,
        wol_sender: Callable[[str, str], bytes] = send_wol_packet,
        wol_wait_seconds: float = 45.0,
        wol_poll_interval: float = 1.5,
        dpi: int = 300,
    ) -> None:
        self._store = store
        self._worker = worker_client or HttpWorkerClient(store)
        self._wol_sender = wol_sender
        self._wol_wait_seconds = wol_wait_seconds
        self._wol_poll_interval = wol_poll_interval
        self._dpi = dpi
        self.gpu_status: GpuStatus = "offline"
        self.last_wake_error: str = ""
        self._wake_lock = asyncio.Lock()

    async def aclose(self) -> None:
        if hasattr(self._worker, "aclose"):
            await self._worker.aclose()

    def _prepare_case_page_sync(
        self,
        img: Image.Image,
        rel_img: str | None,
    ) -> tuple[bytes, bytes]:
        """Encode viewer PNG (optionally saving to session/) + compact 1600px JPEG for VLM."""
        from shared.crops import image_to_png_bytes

        png_bytes = image_to_png_bytes(img)
        if rel_img:
            self._store.save_asset_bytes(rel_img, png_bytes)
        vlm_bytes = encode_vlm_image_bytes(img)
        return png_bytes, vlm_bytes

    async def _extract_prepared_pages_concurrent(
        self,
        prepared: list[tuple[int, str, bytes, DocumentKind | None]],
        on_page_done: Callable[[int, str], Awaitable[None]] | None = None,
        job_id: str | None = None,
    ) -> list[tuple[DocumentKind, dict[str, Any]]]:
        """Fan out page extraction cleanly with bounded 2-slot RTX 4080 concurrency (#45)."""
        sem = asyncio.Semaphore(2)
        completed = 0
        accepts_job_id = "job_id" in inspect.signature(self._worker.extract_page).parameters

        async def _run_one(
            _idx: int, label: str, vlm_bytes: bytes, hint: DocumentKind | None
        ) -> tuple[DocumentKind, dict[str, Any]]:
            nonlocal completed
            async with sem:
                if accepts_job_id and job_id:
                    res = await self._worker.extract_page(
                        vlm_bytes, kind_hint=hint, job_id=job_id
                    )  # type: ignore[call-arg]
                else:
                    res = await self._worker.extract_page(vlm_bytes, kind_hint=hint)
            completed += 1
            if on_page_done:
                await on_page_done(completed, label)
            kind: DocumentKind = res.get("kind", "Unknown")
            fields = res.get("fields") or {}
            return kind, fields

        return list(
            await asyncio.gather(
                *[_run_one(idx, lbl, buf, hint) for idx, lbl, buf, hint in prepared]
            )
        )

    def _finalize_single_case_sync(
        self,
        case_id: str,
        worker_online: bool,
        documents: list[DocumentArtifact],
        page_results: list[
            tuple[str, str, int, Image.Image, list[dict[str, Any]], DocumentKind, dict[str, Any]]
        ],
    ) -> InspectionCase:
        """Build Stage A / Stage B case, slice crops, and persist on worker thread."""
        has_tr13b = any(k == "TR-13B" for _, _, _, _, _, k, _ in page_results)
        has_tr13a = any(
            k in {"TR-13A_P1", "TR-13A_P2", "TR-13A_P3"} for _, _, _, _, _, k, _ in page_results
        )
        stage = "stage_b" if (has_tr13b and not has_tr13a) else "stage_a"

        crops: dict[str, FieldCropMeta] = {}
        if stage == "stage_b":
            merged_fields: dict[str, Any] = {}
            for doc_id, _, pg_idx, img, text_lines, kind, fields in page_results:
                crops.update(
                    self._save_template_crops(
                        case_id, doc_id, pg_idx, img, kind, text_lines=text_lines
                    )
                )
                if kind == "TR-13B":
                    merged_fields.update(fields)
            stage_b = self._build_stage_b_from_fields(merged_fields)
            label = (
                f"TR-13B #{stage_b.control_number}"
                if stage_b.control_number
                else f"TR-13B ({documents[0].filename})"
            )
            case = InspectionCase(
                case_id=case_id,
                stage="stage_b",
                display_label=label,
                documents=documents,
                stage_b=stage_b,
                crops=crops,
                manual_fallback=not worker_online,
            )
        else:
            stage_a = StageAData()
            for doc_id, _, pg_idx, img, text_lines, kind, fields in page_results:
                crops.update(
                    self._save_template_crops(
                        case_id, doc_id, pg_idx, img, kind, text_lines=text_lines
                    )
                )
                rev_str = str(fields.get("form_revision", "") or "").strip().lower()
                is_non_0826 = bool(rev_str) and "08/26" not in rev_str
                if isinstance(fields.get("bboxes"), dict) and fields["bboxes"]:
                    dyn_crops = self._save_dynamic_crops(
                        case_id, doc_id, pg_idx, img, fields["bboxes"]
                    )
                    if kind == "Vehicle_Title":
                        if "title_state" in dyn_crops:
                            crops["title_state"] = dyn_crops["title_state"]
                        for k, meta in dyn_crops.items():
                            crops.setdefault(k, meta)
                    elif kind == "TR-13A_P1" and is_non_0826 and not text_lines:
                        crops.update(dyn_crops)
                self._apply_extracted_to_stage_a(
                    stage_a, kind, fields, doc_id, page_index=pg_idx
                )
                if (
                    kind == "TR-13A_P1"
                    and not fields.get("title_state_inferred", True)
                    and "title_state" not in crops
                    and "title_number" in crops
                ):
                    crops["title_state"] = crops["title_number"].model_copy(
                        update={"field": "title_state"}
                    )
            stage_a = StageAData.model_validate(stage_a.model_dump())
            label = (
                f"{stage_a.owner_name} ({stage_a.vin[-6:]})"
                if stage_a.owner_name and stage_a.vin
                else stage_a.owner_name
                or (f"VIN ...{stage_a.vin[-6:]}" if stage_a.vin else documents[0].filename)
            )
            case = InspectionCase(
                case_id=case_id,
                stage="stage_a",
                display_label=label,
                documents=documents,
                stage_a=stage_a,
                crops=crops,
                manual_fallback=not worker_online,
            )

        recompute_case_flags(case)
        return self._store.upsert_case(case)

    def _dispatch_wol(self, mac: str, broadcast_ip: str, worker_url: str) -> None:
        """Invoke wol_sender compatibly (passes worker_url when supported, else per-target)."""
        sig = inspect.signature(self._wol_sender)
        if "worker_url" in sig.parameters:
            self._wol_sender(mac, broadcast_ip, worker_url=worker_url)
            return
        targets = resolve_wol_targets(broadcast_ip, worker_url=worker_url)
        last_err: OSError | None = None
        sent = 0
        for target in targets:
            try:
                self._wol_sender(mac, target)
                sent += 1
            except OSError as exc:
                last_err = exc
        if sent == 0 and last_err is not None:
            raise last_err

    async def wake_worker(
        self,
        on_gpu_status: GpuStatusCallback | None = None,
        *,
        wait_timeout: float | None = None,
    ) -> dict[str, Any]:
        """Probe 4080 server, send Wake-on-LAN burst with retry if offline, and report result."""
        if self._wake_lock.locked():
            return {
                "ok": False,
                "gpu_status": self.gpu_status,
                "sent_wol": False,
                "message": "Already waking or reconnecting to the 4080 server...",
            }
        async with self._wake_lock:
            if await self._worker.check_health():
                self.last_wake_error = ""
                self.gpu_status = "ready"
                if on_gpu_status:
                    await on_gpu_status("ready")
                return {
                    "ok": True,
                    "gpu_status": "ready",
                    "sent_wol": False,
                    "message": "4080 server is online.",
                }

            cfg = self._store.load_hub_config()
            mac = (cfg.worker_mac_address or "").strip()
            if not mac:
                msg = (
                    "4080 server is unreachable. Enter its MAC address in Officer Profile "
                    "to enable Wake-on-LAN."
                )
                self.last_wake_error = msg
                self.gpu_status = "offline"
                if on_gpu_status:
                    await on_gpu_status("offline")
                return {"ok": False, "gpu_status": "offline", "sent_wol": False, "message": msg}

            if not is_configured_mac(mac):
                msg = f"Invalid 4080 MAC address configured for Wake-on-LAN: {mac}"
                self.last_wake_error = msg
                self.gpu_status = "offline"
                if on_gpu_status:
                    await on_gpu_status("offline")
                return {"ok": False, "gpu_status": "offline", "sent_wol": False, "message": msg}

            try:
                self._dispatch_wol(mac, cfg.worker_broadcast_ip, cfg.worker_url)
            except (ValueError, OSError) as exc:
                msg = f"Failed to send Wake-on-LAN packet: {exc}"
                self.last_wake_error = msg
                self.gpu_status = "offline"
                if on_gpu_status:
                    await on_gpu_status("offline")
                return {"ok": False, "gpu_status": "offline", "sent_wol": False, "message": msg}

            self.last_wake_error = ""
            self.gpu_status = "waking"
            if on_gpu_status:
                await on_gpu_status("waking")

            total_wait = self._wol_wait_seconds if wait_timeout is None else max(0.0, wait_timeout)
            started = time.monotonic()
            deadline = started + total_wait
            resend_after = min(10.0, total_wait * 0.4) if total_wait >= 0.5 else total_wait + 1.0
            resent = False

            while time.monotonic() < deadline:
                await asyncio.sleep(self._wol_poll_interval)
                if not resent and (time.monotonic() - started) >= resend_after:
                    resent = True
                    try:
                        self._dispatch_wol(mac, cfg.worker_broadcast_ip, cfg.worker_url)
                    except (ValueError, OSError):
                        pass
                if await self._worker.check_health():
                    self.last_wake_error = ""
                    self.gpu_status = "ready"
                    if on_gpu_status:
                        await on_gpu_status("ready")
                    return {
                        "ok": True,
                        "gpu_status": "ready",
                        "sent_wol": True,
                        "message": "4080 server woke up and is now connected.",
                    }

            msg = (
                "4080 server did not respond after Wake-on-LAN. Check that the 4080 PC "
                "is powered on and connected to the LAN."
            )
            self.last_wake_error = msg
            self.gpu_status = "offline"
            if on_gpu_status:
                await on_gpu_status("offline")
            return {"ok": False, "gpu_status": "offline", "sent_wol": True, "message": msg}

    async def ensure_worker_ready(
        self,
        on_gpu_status: GpuStatusCallback | None = None,
    ) -> bool:
        """Probe 4080 worker; send Wake-on-LAN if asleep; degrade cleanly if powered off."""
        res = await self.wake_worker(on_gpu_status=on_gpu_status)
        if res["ok"]:
            return True
        self.gpu_status = "manual"
        if on_gpu_status:
            await on_gpu_status("manual")
        return False

    async def probe_worker_status(
        self,
        on_gpu_status: GpuStatusCallback | None = None,
    ) -> bool:
        """Fast non-blocking /health probe without WoL wait (for live Server Connected pill)."""
        online = await self._worker.check_health()
        new_status: GpuStatus = "ready" if online else "offline"
        if new_status != self.gpu_status:
            self.gpu_status = new_status
            if on_gpu_status:
                await on_gpu_status(new_status)
        return online

    def _save_template_crops(
        self,
        case_id: str,
        doc_id: str,
        page_index: int,
        image: Image.Image,
        kind: DocumentKind,
        text_lines: list[dict[str, Any]] | None = None,
    ) -> dict[str, FieldCropMeta]:
        crops_meta: dict[str, FieldCropMeta] = {}
        template_map: dict[str, tuple[str, int]] = {
            "TR-13A_P1": ("tr13a_0826", 0),
            "TR-13A_P2": ("tr13a_0826", 1),
            "TR-13A_P3": ("tr13a_0826", 2),
            "TR-13B": ("tr13b_0417", 0),
        }
        if kind not in template_map:
            return crops_meta

        from shared.crops import extract_template_crops

        tpl_name, tpl_page = template_map[kind]
        sliced = extract_template_crops(
            image, tpl_name, page_index=tpl_page, text_lines=text_lines
        )
        for field_name, res in sliced.items():
            rel_crop = f"cases/{case_id}/crops/{doc_id}_p{page_index}_{field_name}.png"
            self._store.save_asset_bytes(rel_crop, res.png_bytes)
            enh_url = ""
            if res.enhanced_png_bytes:
                rel_enh = f"cases/{case_id}/crops/{doc_id}_p{page_index}_{field_name}_red.png"
                self._store.save_asset_bytes(rel_enh, res.enhanced_png_bytes)
                enh_url = f"/api/assets/{rel_enh}"
            crops_meta[field_name] = FieldCropMeta(
                field=field_name,
                document_id=doc_id,
                page_index=page_index,
                bbox=res.bbox,
                crop_url=f"/api/assets/{rel_crop}",
                enhanced_crop_url=enh_url,
            )
        return crops_meta

    def _save_dynamic_crops(
        self,
        case_id: str,
        doc_id: str,
        page_index: int,
        image: Image.Image,
        raw_bboxes: dict[str, Any],
    ) -> dict[str, FieldCropMeta]:
        parsed_bboxes: dict[str, tuple[float, float, float, float]] = {}
        for field_name, coords in (raw_bboxes or {}).items():
            if isinstance(coords, (list, tuple)) and len(coords) == 4:
                try:
                    parsed_bboxes[field_name] = (
                        float(coords[0]),
                        float(coords[1]),
                        float(coords[2]),
                        float(coords[3]),
                    )
                except (TypeError, ValueError):
                    continue
        if not parsed_bboxes:
            return {}
        from shared.crops import extract_dynamic_crops

        sliced = extract_dynamic_crops(image, parsed_bboxes)
        crops_meta: dict[str, FieldCropMeta] = {}
        for field_name, res in sliced.items():
            rel_crop = f"cases/{case_id}/crops/{doc_id}_p{page_index}_dyn_{field_name}.png"
            self._store.save_asset_bytes(rel_crop, res.png_bytes)
            crops_meta[field_name] = FieldCropMeta(
                field=field_name,
                document_id=doc_id,
                page_index=page_index,
                bbox=res.bbox,
                crop_url=f"/api/assets/{rel_crop}",
            )
        return crops_meta

    def _apply_extracted_to_stage_a(
        self,
        stage_a: StageAData,
        kind: DocumentKind,
        fields: dict[str, Any],
        doc_id: str,
        page_index: int = 0,
    ) -> None:
        if kind == "TR-13A_P1":
            if _as_str(fields.get("owner_name")):
                stage_a.owner_name = _as_str(fields["owner_name"])
            for name_attr in ("owner_first_name", "owner_middle_name", "owner_last_name"):
                if _as_str(fields.get(name_attr)):
                    setattr(stage_a, name_attr, _as_str(fields[name_attr]))
            if _as_str(fields.get("owner_phone")):
                stage_a.owner_phone = _as_str(fields["owner_phone"])
                src = _as_str(fields.get("owner_phone_source"))
                stage_a.owner_phone_source = (
                    src if src in {"form", "margin", "manual", "missing"} else "form"
                )
            otype = _as_str(fields.get("ownership_type"))
            if otype in {"Individual", "Business"}:
                stage_a.ownership_type = otype
                stage_a.ownership_confidence = _apply_safe_float(
                    fields.get("ownership_confidence"), 0.0
                )
            if _as_str(fields.get("form_revision")):
                stage_a.form_revision = _as_str(fields["form_revision"])
            if isinstance(fields.get("owner_address"), dict):
                stage_a.owner_address = _coerce_address(fields["owner_address"])
            for attr in (
                "vin",
                "year",
                "make",
                "model",
                "vehicle_color",
                "dealer_number",
                "title_number",
                "dln_state",
                "applicant_dln",
                "mi_dln",
                "tr13a_repairs_explanation",
                "failed_previous_inspection_date",
            ):
                coerced = _as_str(fields.get(attr))
                if coerced:
                    setattr(stage_a, attr, coerced)
            if fields.get("has_dln") is not None:
                stage_a.has_dln = _parse_bool(fields["has_dln"], default=False)
            failed_prev = _parse_optional_bool(fields.get("failed_previous_inspection"))
            if failed_prev is not None:
                stage_a.failed_previous_inspection = failed_prev
            if _as_str(fields.get("title_state")) and stage_a.title_state_inferred:
                stage_a.title_state = _as_str(fields["title_state"])
                stage_a.title_state_inferred = _parse_bool(
                    fields.get("title_state_inferred"), default=True
                )

        elif kind == "TR-13A_P2":
            raw_parts = fields.get("major_parts")
            if isinstance(raw_parts, list):
                for row in raw_parts:
                    if isinstance(row, dict) and any(_as_str(v) for v in row.values()):
                        stage_a.tr13a_major_parts.append(_coerce_major_part(row))

        elif kind == "TR-13A_P3":
            if _as_str(fields.get("mechanic_page3_vin")):
                stage_a.mechanic_page3_vin = _as_str(fields["mechanic_page3_vin"])
            if _as_str(fields.get("tr13a_part4_repairs_inspected")):
                stage_a.tr13a_part4_repairs_inspected = _as_str(
                    fields["tr13a_part4_repairs_inspected"]
                )
            raw_mechs = fields.get("mechanics")
            if isinstance(raw_mechs, list):
                for mech in raw_mechs:
                    if isinstance(mech, dict):
                        stage_a.mechanics.append(_coerce_mechanic(mech))
            if stage_a.mechanics and not stage_a.mechanic_number:
                stage_a.mechanic_number = stage_a.mechanics[0].certificate_number

        elif kind == "Vehicle_Title":
            if _as_str(fields.get("vin")) and not stage_a.vin:
                stage_a.vin = _as_str(fields["vin"])
            if _as_str(fields.get("title_number")) and not stage_a.title_number:
                stage_a.title_number = _as_str(fields["title_number"])
            if _as_str(fields.get("title_state")) and (
                page_index == 0 or stage_a.title_state_inferred
            ):
                stage_a.title_state = _as_str(fields["title_state"])
                stage_a.title_state_inferred = _parse_bool(
                    fields.get("title_state_inferred"), default=False
                )
            if _as_str(fields.get("owner_name")) and not stage_a.owner_name:
                stage_a.owner_name = _as_str(fields["owner_name"])
            if (
                _as_str(fields.get("police_complaint_number"))
                and not stage_a.police_complaint_number
            ):
                stage_a.police_complaint_number = _as_str(fields["police_complaint_number"])

        elif kind == "Receipt":
            raw_parts = fields.get("parts")
            if isinstance(raw_parts, list):
                for item in raw_parts:
                    if isinstance(item, dict):
                        stage_a.receipt_parts.append(
                            ReceiptPartItem(
                                part_name=_as_str(item.get("part_name")),
                                seller=_as_str(item.get("seller")),
                                invoice_or_donor_vin=_as_str(item.get("invoice_or_donor_vin")),
                                source_document_id=doc_id,
                                source_page_index=page_index,
                            )
                        )
            if _as_str(fields.get("owner_phone")) and not stage_a.owner_phone:
                stage_a.owner_phone = _as_str(fields["owner_phone"])
                stage_a.owner_phone_source = "margin"

    def _build_stage_b_from_fields(self, fields: dict[str, Any]) -> StageBData:
        addr_dict = fields.get("inspection_address")
        parts_raw = fields.get("parts_labeling_items")
        parts_items: list[PartsLabelingItem] = []
        if isinstance(parts_raw, list):
            for item in parts_raw:
                if isinstance(item, dict):
                    coerced = _coerce_part_labeling_item(item)
                    if coerced is not None:
                        parts_items.append(coerced)
        missing_checked = _parse_bool(fields.get("public_vin_plate_missing_checked"), default=False)
        return StageBData(
            control_number=_as_str(fields.get("control_number")),
            records_inspection_duration_min=_safe_int(
                fields.get("records_inspection_duration_min")
            ),
            records_inspection_date=_as_str(fields.get("records_inspection_date")),
            dealer_number=_as_str(fields.get("dealer_number")),
            physical_inspection_duration_min=_safe_int(
                fields.get("physical_inspection_duration_min")
            ),
            physical_inspection_date=_as_str(fields.get("physical_inspection_date")),
            inspection_fee=_as_str(fields.get("inspection_fee")),
            lein_ncic_check_date=_as_str(fields.get("lein_ncic_check_date")),
            inspection_address=_coerce_address(addr_dict),
            applicant_full_name=_as_str(fields.get("applicant_full_name")),
            applicant_first_name=_as_str(fields.get("applicant_first_name")),
            applicant_middle_name=_as_str(fields.get("applicant_middle_name")),
            applicant_last_name=_as_str(fields.get("applicant_last_name")),
            has_dln=_parse_bool(fields.get("has_dln"), default=True),
            dln_state=_as_str(fields.get("dln_state")) or "MI",
            dln_number=_as_str(fields.get("dln_number")),
            public_vin_plate_missing_checked=missing_checked,
            missing_vin_plate_reason=_as_str(fields.get("missing_vin_plate_reason")),
            public_vin=_as_str(fields.get("public_vin")),
            engine_number=_as_str(fields.get("engine_number")),
            unibody_secondary_vin=_as_str(fields.get("unibody_secondary_vin")),
            frame_secondary_vin=_as_str(fields.get("frame_secondary_vin")),
            transmission_number=_as_str(fields.get("transmission_number")),
            federal_cert_label_vin=_as_str(fields.get("federal_cert_label_vin")),
            requires_parts_labeling=_parse_bool(
                fields.get("requires_parts_labeling"), default=False
            ),
            parts_labeling_items=parts_items,
            comments=_as_str(fields.get("comments")),
            officer_badge_number=_as_str(fields.get("officer_badge_number")),
            vehicle_passed=_parse_optional_bool(fields.get("vehicle_passed")),
            svi_number=_as_str(fields.get("svi_number")),
            police_complaint_number=_as_str(fields.get("police_complaint_number")),
            owner_name=_as_str(fields.get("owner_name")),
            title_number_and_state=_as_str(fields.get("title_number_and_state")),
        )

    async def ingest_single_case(
        self,
        files: list[tuple[str, bytes]],
        on_gpu_status: GpuStatusCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> InspectionCase:
        """Per-Case Drop (+ New Case): group all dropped files into one vehicle case."""
        worker_online = await self.ensure_worker_ready(on_gpu_status)
        case_id = f"case-{uuid.uuid4().hex[:8]}"

        # Step 1 (offloaded to thread): render PDFs, save viewer PNGs, encode 1600px JPEG for VLM
        rendered_files: list[dict[str, Any]] = []
        vlm_jobs: list[tuple[int, str, bytes, DocumentKind | None]] = []
        meta_per_page: list[tuple[int, int]] = []
        total_files = max(1, len(files))

        try:
            for file_idx, (filename, raw_bytes) in enumerate(files):
                doc_id = f"doc-{uuid.uuid4().hex[:8]}"
                safe_name = _safe_upload_name(filename)
                if on_progress:
                    await on_progress(
                        case_id,
                        f"Rendering {safe_name} ({file_idx + 1} of {total_files})...",
                        0.08 + 0.12 * (file_idx / total_files),
                    )
                await asyncio.to_thread(
                    self._store.save_asset_bytes,
                    f"cases/{case_id}/pdfs/{doc_id}_{safe_name}",
                    raw_bytes,
                )
                pages = await asyncio.to_thread(
                    render_pdf_pages_with_text, raw_bytes, safe_name, dpi=self._dpi
                )
                page_urls: list[str] = []
                page_records: list[dict[str, Any]] = []
                for pg_idx, (img, text_lines) in enumerate(pages):
                    rel_img = f"cases/{case_id}/pages/{doc_id}_p{pg_idx}.png"
                    _, vlm_bytes = await asyncio.to_thread(
                        self._prepare_case_page_sync, img, rel_img
                    )
                    page_urls.append(f"/api/assets/{rel_img}")
                    hint = detect_kind_from_text_layer(text_lines)
                    if worker_online:
                        job_idx = len(vlm_jobs)
                        vlm_jobs.append((job_idx, f"{safe_name} p.{pg_idx + 1}", vlm_bytes, hint))
                        meta_per_page.append((file_idx, pg_idx))
                    page_records.append({
                        "doc_id": doc_id,
                        "safe_name": safe_name,
                        "pg_idx": pg_idx,
                        "img": img,
                        "text_lines": text_lines,
                        "kind": hint or _guess_kind_offline(safe_name, pg_idx, len(pages)),
                        "fields": {},
                    })
                rendered_files.append({
                    "doc_id": doc_id,
                    "safe_name": safe_name,
                    "page_urls": page_urls,
                    "pages": page_records,
                })

            # Step 2: Run 2-page concurrent VLM extraction on 4080 worker
            if worker_online and vlm_jobs:
                total_pages = max(1, len(vlm_jobs))
                if on_progress:
                    await on_progress(
                        case_id,
                        f"Extracting {total_pages} page(s) on server...",
                        0.22,
                    )

                async def _on_pg_done(done_count: int, label: str) -> None:
                    if on_progress:
                        await on_progress(
                            case_id,
                            f"Extracted {label} ({done_count} of {total_pages})...",
                            0.22 + 0.68 * (done_count / total_pages),
                        )

                extracted = await self._extract_prepared_pages_concurrent(
                    vlm_jobs, _on_pg_done, job_id=case_id
                )
                for (f_idx, pg_idx), (kind, fields) in zip(meta_per_page, extracted, strict=True):
                    rendered_files[f_idx]["pages"][pg_idx]["kind"] = kind
                    rendered_files[f_idx]["pages"][pg_idx]["fields"] = fields

            page_results: list[
                tuple[
                    str, str, int, Image.Image, list[dict[str, Any]], DocumentKind, dict[str, Any]
                ]
            ] = []
            documents: list[DocumentArtifact] = []
            for f_info in rendered_files:
                pages_list = f_info["pages"]
                doc_kind: DocumentKind = pages_list[0]["kind"] if pages_list else "Unknown"
                documents.append(
                    DocumentArtifact(
                        document_id=f_info["doc_id"],
                        filename=f_info["safe_name"],
                        kind=doc_kind,
                        page_count=len(pages_list),
                        page_image_urls=f_info["page_urls"],
                    )
                )
                for pr in pages_list:
                    page_results.append(
                        (
                            pr["doc_id"],
                            pr["safe_name"],
                            pr["pg_idx"],
                            pr["img"],
                            pr["text_lines"],
                            pr["kind"],
                            pr["fields"],
                        )
                    )

            if on_progress:
                await on_progress(case_id, "Preparing field crops & validation...", 0.94)
            return await asyncio.to_thread(
                self._finalize_single_case_sync,
                case_id,
                worker_online,
                documents,
                page_results,
            )
        except BaseException:
            # Never leave orphaned citizen PII files on disk on failure/cancellation (#52)
            self._store.wipe_case(case_id)
            raise

    def _finalize_bulk_batch_sync(
        self,
        worker_online: bool,
        parsed_docs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Auto-group TR-13A + Title, isolate TR-13B & Receipts, and save crops on worker thread."""
        created_cases: list[InspectionCase] = []
        created_receipts: list[UnassignedReceipt] = []

        # Track Stage A cases created in this batch (and existing open Stage A cases) for grouping
        stage_a_by_vin: dict[str, InspectionCase] = {}
        stage_a_by_owner: dict[str, InspectionCase] = {}
        for existing in self._store.list_cases_snapshot():
            if existing.stage == "stage_a" and existing.stage_a:
                if existing.stage_a.vin:
                    stage_a_by_vin[normalize_vin(existing.stage_a.vin).normalized] = existing
                if existing.stage_a.owner_name:
                    stage_a_by_owner[existing.stage_a.owner_name.strip().lower()] = existing

        # Process TR-13A & TR-13B first so Vehicle Titles can merge onto their matching Stage A case
        priority_order = {
            "TR-13A_P1": 0,
            "TR-13A_P2": 0,
            "TR-13A_P3": 0,
            "TR-13B": 1,
            "Vehicle_Title": 2,
            "Receipt": 3,
        }
        parsed_docs.sort(key=lambda d: priority_order.get(d["primary_kind"], 4))

        for item in parsed_docs:
            pk: DocumentKind = item["primary_kind"]
            safe_name: str = item["filename"]
            raw_bytes: bytes = item["raw_bytes"]
            page_entries = item["pages"]

            if pk == "TR-13B":
                case_id = f"case-{uuid.uuid4().hex[:8]}"
                doc_id = f"doc-{uuid.uuid4().hex[:8]}"
                self._store.save_asset_bytes(
                    f"cases/{case_id}/pdfs/{doc_id}_{safe_name}", raw_bytes
                )
                page_urls: list[str] = []
                crops: dict[str, FieldCropMeta] = {}
                merged: dict[str, Any] = {}
                for pg_idx, img, text_lines, kind, fields in page_entries:
                    from shared.crops import image_to_png_bytes

                    rel_img = f"cases/{case_id}/pages/{doc_id}_p{pg_idx}.png"
                    self._store.save_asset_bytes(rel_img, image_to_png_bytes(img))
                    page_urls.append(f"/api/assets/{rel_img}")
                    crops.update(
                        self._save_template_crops(
                            case_id, doc_id, pg_idx, img, kind, text_lines=text_lines
                        )
                    )
                    merged.update(fields)
                stage_b = self._build_stage_b_from_fields(merged)
                case = InspectionCase(
                    case_id=case_id,
                    stage="stage_b",
                    display_label=(
                        f"TR-13B #{stage_b.control_number}"
                        if stage_b.control_number
                        else f"TR-13B ({safe_name})"
                    ),
                    documents=[
                        DocumentArtifact(
                            document_id=doc_id,
                            filename=safe_name,
                            kind="TR-13B",
                            page_count=len(page_entries),
                            page_image_urls=page_urls,
                        )
                    ],
                    stage_b=stage_b,
                    crops=crops,
                    manual_fallback=not worker_online,
                )
                recompute_case_flags(case)
                self._store.upsert_case(case)
                created_cases.append(case)

            elif pk in {"TR-13A_P1", "TR-13A_P2", "TR-13A_P3"}:
                case_id = f"case-{uuid.uuid4().hex[:8]}"
                doc_id = f"doc-{uuid.uuid4().hex[:8]}"
                self._store.save_asset_bytes(
                    f"cases/{case_id}/pdfs/{doc_id}_{safe_name}", raw_bytes
                )
                page_urls = []
                crops = {}
                stage_a = StageAData()
                for pg_idx, img, text_lines, kind, fields in page_entries:
                    from shared.crops import image_to_png_bytes

                    rel_img = f"cases/{case_id}/pages/{doc_id}_p{pg_idx}.png"
                    self._store.save_asset_bytes(rel_img, image_to_png_bytes(img))
                    page_urls.append(f"/api/assets/{rel_img}")
                    crops.update(
                        self._save_template_crops(
                            case_id, doc_id, pg_idx, img, kind, text_lines=text_lines
                        )
                    )
                    rev_str = str(fields.get("form_revision", "") or "").strip().lower()
                    is_non_0826 = bool(rev_str) and "08/26" not in rev_str
                    if (
                        kind == "TR-13A_P1"
                        and is_non_0826
                        and not text_lines
                        and isinstance(fields.get("bboxes"), dict)
                        and fields["bboxes"]
                    ):
                        crops.update(
                            self._save_dynamic_crops(case_id, doc_id, pg_idx, img, fields["bboxes"])
                        )
                    self._apply_extracted_to_stage_a(
                        stage_a, kind, fields, doc_id, page_index=pg_idx
                    )
                    if (
                        kind == "TR-13A_P1"
                        and not fields.get("title_state_inferred", True)
                        and "title_state" not in crops
                        and "title_number" in crops
                    ):
                        crops["title_state"] = crops["title_number"].model_copy(
                            update={"field": "title_state"}
                        )
                stage_a = StageAData.model_validate(stage_a.model_dump())
                label = (
                    f"{stage_a.owner_name} ({stage_a.vin[-6:]})"
                    if stage_a.owner_name and stage_a.vin
                    else stage_a.owner_name or safe_name
                )
                case = InspectionCase(
                    case_id=case_id,
                    stage="stage_a",
                    display_label=label,
                    documents=[
                        DocumentArtifact(
                            document_id=doc_id,
                            filename=safe_name,
                            kind=pk,
                            page_count=len(page_entries),
                            page_image_urls=page_urls,
                        )
                    ],
                    stage_a=stage_a,
                    crops=crops,
                    manual_fallback=not worker_online,
                )
                recompute_case_flags(case)
                self._store.upsert_case(case)
                created_cases.append(case)
                if stage_a.vin:
                    stage_a_by_vin[normalize_vin(stage_a.vin).normalized] = case
                if stage_a.owner_name:
                    stage_a_by_owner[stage_a.owner_name.strip().lower()] = case

            elif pk == "Vehicle_Title":
                title_fields = page_entries[0][4] if page_entries else {}
                t_vin = normalize_vin(str(title_fields.get("vin", ""))).normalized
                t_owner = str(title_fields.get("owner_name", "")).strip().lower()
                target = (stage_a_by_vin.get(t_vin) if t_vin else None) or (
                    stage_a_by_owner.get(t_owner) if t_owner else None
                )
                if target is None:
                    case_id = f"case-{uuid.uuid4().hex[:8]}"
                    target = InspectionCase(
                        case_id=case_id,
                        stage="stage_a",
                        display_label=title_fields.get("owner_name") or safe_name,
                        stage_a=StageAData(),
                        manual_fallback=not worker_online,
                    )
                    created_cases.append(target)
                doc_id = f"doc-{uuid.uuid4().hex[:8]}"
                self._store.save_asset_bytes(
                    f"cases/{target.case_id}/pdfs/{doc_id}_{safe_name}", raw_bytes
                )
                page_urls = []
                for pg_idx, img, _text_lines, kind, fields in page_entries:
                    from shared.crops import image_to_png_bytes

                    rel_img = f"cases/{target.case_id}/pages/{doc_id}_p{pg_idx}.png"
                    self._store.save_asset_bytes(rel_img, image_to_png_bytes(img))
                    page_urls.append(f"/api/assets/{rel_img}")
                    if isinstance(fields.get("bboxes"), dict) and fields["bboxes"]:
                        dyn_crops = self._save_dynamic_crops(
                            target.case_id, doc_id, pg_idx, img, fields["bboxes"]
                        )
                        if "title_state" in dyn_crops:
                            target.crops["title_state"] = dyn_crops["title_state"]
                        for k, meta in dyn_crops.items():
                            target.crops.setdefault(k, meta)
                    if target.stage_a:
                        self._apply_extracted_to_stage_a(
                            target.stage_a, kind, fields, doc_id, page_index=pg_idx
                        )
                if target.stage_a is not None:
                    target.stage_a = StageAData.model_validate(target.stage_a.model_dump())
                target.documents.append(
                    DocumentArtifact(
                        document_id=doc_id,
                        filename=safe_name,
                        kind="Vehicle_Title",
                        page_count=len(page_entries),
                        page_image_urls=page_urls,
                    )
                )
                recompute_case_flags(target)
                self._store.upsert_case(target)

            else:
                # Receipts (and Unknown docs) route to the Unassigned Receipts tray
                # because parts receipts typically carry DONOR vehicle VINs!
                receipt_id = f"rcpt-{uuid.uuid4().hex[:8]}"
                doc_id = f"doc-{uuid.uuid4().hex[:8]}"
                self._store.save_asset_bytes(
                    f"receipts/{receipt_id}/pdfs/{doc_id}_{safe_name}", raw_bytes
                )
                page_urls = []
                extracted_parts: list[ReceiptPartItem] = []
                donor_vins: list[str] = []
                seller_hint = ""
                for pg_idx, img, _text_lines, _, fields in page_entries:
                    from shared.crops import image_to_png_bytes

                    rel_img = f"receipts/{receipt_id}/pages/{doc_id}_p{pg_idx}.png"
                    self._store.save_asset_bytes(rel_img, image_to_png_bytes(img))
                    page_urls.append(f"/api/assets/{rel_img}")
                    if not seller_hint and fields.get("seller"):
                        seller_hint = str(fields["seller"])
                    donor_vins.extend(fields.get("donor_vins") or [])
                    for part in fields.get("parts") or []:
                        if isinstance(part, dict):
                            extracted_parts.append(
                                ReceiptPartItem(
                                    part_name=str(part.get("part_name", "")),
                                    seller=str(part.get("seller", "") or seller_hint),
                                    invoice_or_donor_vin=str(
                                        part.get("invoice_or_donor_vin", "")
                                    ),
                                    source_document_id=doc_id,
                                    source_page_index=pg_idx,
                                )
                            )
                rec = UnassignedReceipt(
                    receipt_id=receipt_id,
                    document=DocumentArtifact(
                        document_id=doc_id,
                        filename=safe_name,
                        kind="Receipt",
                        page_count=len(page_entries),
                        page_image_urls=page_urls,
                    ),
                    extracted_parts=extracted_parts,
                    detected_donor_vins=donor_vins,
                    seller_hint=seller_hint,
                )
                self._store.upsert_unassigned_receipt(rec)
                created_receipts.append(rec)

        return {
            "cases": created_cases,
            "unassigned_receipts": created_receipts,
            "manual_fallback": not worker_online,
        }

    async def ingest_bulk_batch(
        self,
        files: list[tuple[str, bytes]],
        on_gpu_status: GpuStatusCallback | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """Bulk Batch Drop: auto-group TR-13A + Title by VIN/Owner, isolate TR-13B & Receipts."""
        worker_online = await self.ensure_worker_ready(on_gpu_status)

        parsed_docs: list[dict[str, Any]] = []
        vlm_jobs: list[tuple[int, str, bytes, DocumentKind | None]] = []
        meta_per_page: list[tuple[int, int]] = []
        total_files = max(1, len(files))

        for file_idx, (filename, raw_bytes) in enumerate(files):
            safe_name = _safe_upload_name(filename)
            if on_progress:
                await on_progress(
                    "batch",
                    f"Rendering {safe_name} ({file_idx + 1} of {total_files})...",
                    0.08 + 0.12 * (file_idx / total_files),
                )
            pages = await asyncio.to_thread(
                render_pdf_pages_with_text, raw_bytes, safe_name, dpi=self._dpi
            )
            page_entries: list[list[Any]] = []
            for pg_idx, (img, text_lines) in enumerate(pages):
                # Encode only compact 1600px JPEG here; full-res PNGs encode per-page during save
                # so we never hold BOTH 300-DPI PIL Image and PNG bytes for the whole batch (#61).
                vlm_bytes = await asyncio.to_thread(encode_vlm_image_bytes, img)
                hint = detect_kind_from_text_layer(text_lines)
                if worker_online:
                    job_idx = len(vlm_jobs)
                    vlm_jobs.append((job_idx, f"{safe_name} p.{pg_idx + 1}", vlm_bytes, hint))
                    meta_per_page.append((file_idx, pg_idx))
                kind = hint or _guess_kind_offline(safe_name, pg_idx, len(pages))
                page_entries.append([pg_idx, img, text_lines, kind, {}])

            parsed_docs.append(
                {
                    "filename": safe_name,
                    "raw_bytes": raw_bytes,
                    "primary_kind": _select_primary_kind([p[3] for p in page_entries]),
                    "pages": page_entries,
                }
            )

        if worker_online and vlm_jobs:
            total_pages = max(1, len(vlm_jobs))
            if on_progress:
                await on_progress(
                    "batch",
                    f"Batch extracting {total_pages} page(s) on server...",
                    0.22,
                )

            async def _on_pg_done(done_count: int, label: str) -> None:
                if on_progress:
                    await on_progress(
                        "batch",
                        f"Extracted {label} ({done_count} of {total_pages})...",
                        0.22 + 0.68 * (done_count / total_pages),
                    )

            batch_job_id = f"batch-{uuid.uuid4().hex[:8]}"
            extracted = await self._extract_prepared_pages_concurrent(
                vlm_jobs, _on_pg_done, job_id=batch_job_id
            )
            for (f_idx, pg_idx), (kind, fields) in zip(meta_per_page, extracted, strict=True):
                parsed_docs[f_idx]["pages"][pg_idx][3] = kind
                parsed_docs[f_idx]["pages"][pg_idx][4] = fields

        for d in parsed_docs:
            d["pages"] = [tuple(p) for p in d["pages"]]
            d["primary_kind"] = _select_primary_kind([p[3] for p in d["pages"]])

        if on_progress:
            await on_progress("batch", "Grouping vehicles, titles & receipts...", 0.94)
        return await asyncio.to_thread(
            self._finalize_bulk_batch_sync, worker_online, parsed_docs
        )

    def assign_receipt_to_case(self, receipt_id: str, case_id: str) -> InspectionCase:
        """Move an Unassigned Receipt onto a Stage A case for side-by-side eyeball matching."""
        receipt = self._store.unassigned_receipts.get(receipt_id)
        if receipt is None:
            raise KeyError(f"Unassigned receipt not found: {receipt_id}")
        case = self._store.cases.get(case_id)
        if case is None:
            raise KeyError(f"Case not found: {case_id}")
        if case.stage != "stage_a" or case.stage_a is None:
            raise ValueError("Receipts can only be assigned to Stage A (TR-13A) cases")

        # Relocate rendered page PNGs into the case folder so wiping the receipt doesn't break URLs
        new_urls: list[str] = []
        for idx, old_url in enumerate(receipt.document.page_image_urls):
            old_rel = old_url.removeprefix("/api/assets/")
            old_path = self._store.resolve_asset_path(old_rel)
            if old_path and old_path.exists():
                new_rel = f"cases/{case_id}/pages/{receipt.document.document_id}_p{idx}.png"
                self._store.save_asset_bytes(new_rel, old_path.read_bytes())
                new_urls.append(f"/api/assets/{new_rel}")

        moved_doc = receipt.document.model_copy(update={"page_image_urls": new_urls})
        case.documents.append(moved_doc)
        case.stage_a.receipt_parts.extend(receipt.extracted_parts)
        recompute_case_flags(case)
        self._store.upsert_case(case)
        self._store.wipe_receipt(receipt_id)
        return case
