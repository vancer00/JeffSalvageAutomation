"""PII-free local-time daily rotating page & server activity logger (Issue #46).

Hard privacy invariants:
- Strict field allowlist: never logs uploaded images, filenames, extracted field
  values (names, VINs, DLNs, addresses, phones, comments), raw model outputs, or
  Bearer auth tokens.
- Source LAN IP (`client_ip`) is logged ONLY on `401` auth_failure events inside
  `server-YYYY-MM-DD.jsonl`, never on normal per-page rows.
- All disk I/O is wrapped so logging errors can never fail an extraction request.
"""

from __future__ import annotations

import csv
import json
import re
import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import LogFormat

_JOB_ID_RE = re.compile(r"^(?:case|batch|job)-[0-9a-f]{8,16}$")
_ROTATED_FILE_RE = re.compile(r"^(?:pages|server)-(\d{4}-\d{2}-\d{2})\.(?:jsonl|csv)$")

_ALLOWED_KINDS: frozenset[str] = frozenset(
    {
        "",
        "TR-13A_P1",
        "TR-13A_P2",
        "TR-13A_P3",
        "TR-13B",
        "Receipt",
        "Vehicle_Title",
        "Unknown",
    }
)

_ALLOWED_PASS2_FIELDS: frozenset[str] = frozenset(
    {
        "vin",
        "mechanic_page3_vin",
        "control_number",
        "public_vin",
        "federal_cert_label_vin",
        "dln_number",
        "vehicle_passed",
        "records_inspection_date",
        "physical_inspection_date",
        "lein_ncic_check_date",
        "title_state",
    }
)

PAGE_CSV_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "endpoint",
    "job_id",
    "status",
    "http_status",
    "kind",
    "kind_hint",
    "classification_confidence",
    "pass2_rereads",
    "duration_ms",
    "slow_page",
    "ollama_calls",
    "ollama_load_ms",
    "ollama_eval_ms",
    "prompt_tokens",
    "eval_tokens",
    "json_parse_failed",
    "image_bytes",
    "model",
    "error_type",
)

_ALLOWED_SERVER_EVENTS: frozenset[str] = frozenset(
    {
        "startup",
        "shutdown",
        "worker_exit",
        "worker_restart",
        "ollama_status_change",
        "auth_failure",
    }
)


def sanitize_job_id(raw: str | None) -> str:
    """Allow only short opaque random correlation IDs (blocks PII injection)."""
    cleaned = (raw or "").strip()
    return cleaned if _JOB_ID_RE.fullmatch(cleaned) else ""


def _sanitize_kind(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    return cleaned if cleaned in _ALLOWED_KINDS else "Unknown"


def _sanitize_pass2(fields: list[str] | tuple[str, ...] | None) -> list[str]:
    if not fields:
        return []
    out: list[str] = []
    for item in fields:
        name = str(item or "").strip()
        if name in _ALLOWED_PASS2_FIELDS and name not in out:
            out.append(name)
    return out


def _sanitize_error_type(raw: str | None) -> str:
    """Keep only a safe Python exception class name (never raw error messages)."""
    cleaned = (raw or "").strip()
    return cleaned if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", cleaned) else ""


def _local_now() -> datetime:
    return datetime.now().astimezone()


class PageActivityLogger:
    """Thread-safe daily rotating JSONL/CSV logger strictly outside the repo."""

    def __init__(
        self,
        log_dir: Path,
        *,
        enabled: bool = True,
        log_format: LogFormat = "both",
        retention_days: int = 30,
        slow_page_ms: int = 10000,
        clock: Callable[[], datetime] = _local_now,
    ) -> None:
        self.log_dir = log_dir
        self.enabled = enabled
        self.log_format: LogFormat = log_format
        self.retention_days = max(0, int(retention_days))
        self.slow_page_ms = max(100, int(slow_page_ms))
        self._clock = clock
        self._lock = threading.Lock()
        self._last_pruned_date: date | None = None

    def _prune_if_needed(self, today: date) -> int:
        """Delete rotated pages-*/server-* files older than retention_days."""
        if not self.enabled or self.retention_days <= 0:
            self._last_pruned_date = today
            return 0
        if self._last_pruned_date == today:
            return 0

        cutoff = today - timedelta(days=self.retention_days)
        removed = 0
        try:
            if not self.log_dir.exists():
                self._last_pruned_date = today
                return 0
            for path in self.log_dir.iterdir():
                if not path.is_file():
                    continue
                match = _ROTATED_FILE_RE.fullmatch(path.name)
                if not match:
                    continue
                try:
                    file_day = date.fromisoformat(match.group(1))
                except ValueError:
                    continue
                if file_day < cutoff:
                    try:
                        path.unlink(missing_ok=True)
                        removed += 1
                    except OSError:
                        continue
        except OSError:
            pass
        self._last_pruned_date = today
        return removed

    def prune_old_logs(self) -> int:
        """Force a retention sweep (exposed for tests and startup hooks)."""
        with self._lock:
            self._last_pruned_date = None
            return self._prune_if_needed(self._clock().date())

    def log_page(
        self,
        *,
        endpoint: str,
        status: str,
        http_status: int,
        duration_ms: float,
        image_bytes: int,
        model: str,
        job_id: str | None = None,
        kind: str = "",
        kind_hint: str | None = None,
        classification_confidence: float | None = None,
        pass2_rereads: list[str] | None = None,
        ollama_calls: int = 0,
        ollama_load_ms: int = 0,
        ollama_eval_ms: int = 0,
        prompt_tokens: int = 0,
        eval_tokens: int = 0,
        json_parse_failed: bool = False,
        error_type: str = "",
    ) -> dict[str, Any]:
        """Build a strict allowlisted record and append to today's JSONL/CSV files."""
        now = self._clock()
        day_str = now.date().isoformat()
        dur_int = max(0, int(round(duration_ms)))
        conf_val = (
            round(max(0.0, min(1.0, float(classification_confidence))), 4)
            if classification_confidence is not None
            else None
        )
        p2 = _sanitize_pass2(pass2_rereads)
        record: dict[str, Any] = {
            "timestamp": now.isoformat(timespec="seconds"),
            "endpoint": endpoint if endpoint in {"/v1/extract-page", "/v1/classify"} else "other",
            "job_id": sanitize_job_id(job_id),
            "status": "ok" if status == "ok" else "error",
            "http_status": int(http_status),
            "kind": _sanitize_kind(kind) if kind else "",
            "kind_hint": _sanitize_kind(kind_hint) if kind_hint else "",
            "classification_confidence": conf_val,
            "pass2_rereads": p2,
            "duration_ms": dur_int,
            "slow_page": dur_int >= self.slow_page_ms,
            "ollama_calls": max(0, int(ollama_calls)),
            "ollama_load_ms": max(0, int(ollama_load_ms)),
            "ollama_eval_ms": max(0, int(ollama_eval_ms)),
            "prompt_tokens": max(0, int(prompt_tokens)),
            "eval_tokens": max(0, int(eval_tokens)),
            "json_parse_failed": bool(json_parse_failed),
            "image_bytes": max(0, int(image_bytes)),
            "model": str(model or "")[:80],
            "error_type": _sanitize_error_type(error_type),
        }

        if not self.enabled:
            return record

        with self._lock:
            self._prune_if_needed(now.date())
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                if self.log_format in {"jsonl", "both"}:
                    jsonl_path = self.log_dir / f"pages-{day_str}.jsonl"
                    with jsonl_path.open("a", encoding="utf-8", newline="\n") as fh:
                        fh.write(json.dumps(record, ensure_ascii=True) + "\n")

                if self.log_format in {"csv", "both"}:
                    csv_path = self.log_dir / f"pages-{day_str}.csv"
                    needs_header = not csv_path.exists() or csv_path.stat().st_size == 0
                    with csv_path.open("a", encoding="utf-8", newline="") as fh:
                        writer = csv.writer(fh)
                        if needs_header:
                            writer.writerow(PAGE_CSV_COLUMNS)
                        csv_row = [
                            record["timestamp"],
                            record["endpoint"],
                            record["job_id"],
                            record["status"],
                            record["http_status"],
                            record["kind"],
                            record["kind_hint"],
                            "" if conf_val is None else conf_val,
                            ";".join(p2),
                            record["duration_ms"],
                            "true" if record["slow_page"] else "false",
                            record["ollama_calls"],
                            record["ollama_load_ms"],
                            record["ollama_eval_ms"],
                            record["prompt_tokens"],
                            record["eval_tokens"],
                            "true" if record["json_parse_failed"] else "false",
                            record["image_bytes"],
                            record["model"],
                            record["error_type"],
                        ]
                        writer.writerow(csv_row)
            except OSError:
                # Never fail an extraction request due to disk I/O
                pass

        return record

    def log_server_event(
        self,
        event: str,
        *,
        version: str = "",
        model: str = "",
        tr13b_model: str = "",
        keep_alive: str = "",
        retention_days: int | None = None,
        ollama_reachable: bool | None = None,
        exit_code: int | None = None,
        restart_delay_s: int | None = None,
        endpoint: str = "",
        reason: str = "",
        client_ip: str = "",
    ) -> dict[str, Any]:
        """Append a non-PII server lifecycle or auth_failure event to server-YYYY-MM-DD.jsonl."""
        now = self._clock()
        day_str = now.date().isoformat()
        safe_event = event if event in _ALLOWED_SERVER_EVENTS else "startup"
        record: dict[str, Any] = {
            "timestamp": now.isoformat(timespec="seconds"),
            "event": safe_event,
        }
        if version:
            record["version"] = str(version)[:32]
        if model:
            record["model"] = str(model)[:80]
        if tr13b_model:
            record["tr13b_model"] = str(tr13b_model)[:80]
        if keep_alive:
            record["keep_alive"] = str(keep_alive)[:32]
        if retention_days is not None:
            record["retention_days"] = int(retention_days)
        if ollama_reachable is not None:
            record["ollama_reachable"] = bool(ollama_reachable)
        if exit_code is not None:
            record["exit_code"] = int(exit_code)
        if restart_delay_s is not None:
            record["restart_delay_s"] = max(0, int(restart_delay_s))
        if endpoint:
            record["endpoint"] = str(endpoint)[:64]
        if reason:
            record["reason"] = str(reason)[:80]
        # Hard invariant: client_ip is recorded ONLY on auth_failure events
        if safe_event == "auth_failure" and client_ip:
            record["client_ip"] = str(client_ip)[:64]

        if not self.enabled:
            return record

        with self._lock:
            self._prune_if_needed(now.date())
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                path = self.log_dir / f"server-{day_str}.jsonl"
                with path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(record, ensure_ascii=True) + "\n")
            except OSError:
                pass

        return record
