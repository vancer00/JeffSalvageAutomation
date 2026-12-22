"""Ephemeral session store (7d default) & persistent config store (Issues #8, #51, #52, #85)."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from shared.schemas import InspectionCase, OfficerProfile, UnassignedReceipt

from .config import HubConfig, load_or_create_local_token, resolve_data_dir

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")


def validate_safe_id(raw_id: str) -> str:
    """Reject empty IDs, slashes, dots, drive letters, or control characters (#51)."""
    if not raw_id or not _SAFE_ID_RE.fullmatch(raw_id):
        raise ValueError(f"Invalid identifier: {raw_id!r}")
    return raw_id


def _is_strictly_within(target: Path, root: Path) -> bool:
    """Return True iff resolved target is strictly inside resolved root."""
    try:
        resolved_target = target.resolve()
        resolved_root = root.resolve()
        return resolved_target != resolved_root and resolved_target.is_relative_to(resolved_root)
    except (OSError, ValueError):
        return False


def _atomic_write_text(path: Path, text: str) -> None:
    """Write text atomically via sibling temp file + os.replace (#52)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _quarantine_corrupt_file(path: Path) -> None:
    try:
        backup = path.with_suffix(path.suffix + ".corrupt")
        os.replace(path, backup)
    except OSError:
        pass


class _SessionSnapshot(BaseModel):
    active_case_id: str | None = None
    cases: dict[str, InspectionCase] = Field(default_factory=dict)
    unassigned_receipts: dict[str, UnassignedReceipt] = Field(default_factory=dict)


class EphemeralSessionStore:
    """Manages strictly separated ephemeral session/ PII files and persistent config/ files."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.data_dir = resolve_data_dir(data_dir)
        self.session_dir = self.data_dir / "session"
        self.config_dir = self.data_dir / "config"
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)

        self.local_token = load_or_create_local_token(self.config_dir)
        self.active_case_id: str | None = None
        self.cases: dict[str, InspectionCase] = {}
        self.unassigned_receipts: dict[str, UnassignedReceipt] = {}
        self._load_session_state()

    # ------------------------------------------------------------------
    # Persistent non-PII configuration (preserved across End Shift wipes)
    # ------------------------------------------------------------------
    @property
    def officer_profile_path(self) -> Path:
        return self.config_dir / "officer-profile.json"

    @property
    def hub_config_path(self) -> Path:
        return self.config_dir / "hub-config.json"

    @property
    def portal_mappings_path(self) -> Path:
        return self.config_dir / "portal-mappings.json"

    def load_officer_profile(self) -> OfficerProfile:
        with self._lock:
            if self.officer_profile_path.exists():
                try:
                    return OfficerProfile.model_validate_json(
                        self.officer_profile_path.read_text(encoding="utf-8")
                    )
                except Exception:
                    _quarantine_corrupt_file(self.officer_profile_path)
            return OfficerProfile()

    def save_officer_profile(self, profile: OfficerProfile) -> OfficerProfile:
        with self._lock:
            _atomic_write_text(self.officer_profile_path, profile.model_dump_json(indent=2))
            return profile

    def load_hub_config(self) -> HubConfig:
        with self._lock:
            if self.hub_config_path.exists():
                try:
                    return HubConfig.model_validate_json(
                        self.hub_config_path.read_text(encoding="utf-8")
                    )
                except Exception:
                    _quarantine_corrupt_file(self.hub_config_path)
            return HubConfig()

    def save_hub_config(self, config: HubConfig) -> HubConfig:
        with self._lock:
            _atomic_write_text(self.hub_config_path, config.model_dump_json(indent=2))
            return config

    def load_portal_mappings(self) -> dict[str, Any]:
        with self._lock:
            if self.portal_mappings_path.exists():
                try:
                    parsed = json.loads(self.portal_mappings_path.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict) and isinstance(parsed.get("pages"), dict):
                        return parsed
                except Exception:
                    _quarantine_corrupt_file(self.portal_mappings_path)
            return {"origin": "", "pages": {}}

    def save_portal_mappings(self, mappings: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            _atomic_write_text(self.portal_mappings_path, json.dumps(mappings, indent=2))
            return mappings

    # ------------------------------------------------------------------
    # Ephemeral nightly session storage (strictly under session/)
    # ------------------------------------------------------------------
    @property
    def state_file(self) -> Path:
        return self.session_dir / "state.json"

    def list_cases_snapshot(self) -> list[InspectionCase]:
        """Thread-safe snapshot copies of current cases for background finalizers (#52)."""
        with self._lock:
            return [c.model_copy(deep=True) for c in self.cases.values()]

    def case_dir(self, case_id: str) -> Path:
        safe = validate_safe_id(case_id)
        path = self.session_dir / "cases" / safe
        if not _is_strictly_within(path, self.session_dir / "cases"):
            raise ValueError("Path traversal outside session/cases blocked")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def receipt_dir(self, receipt_id: str) -> Path:
        safe = validate_safe_id(receipt_id)
        path = self.session_dir / "receipts" / safe
        if not _is_strictly_within(path, self.session_dir / "receipts"):
            raise ValueError("Path traversal outside session/receipts blocked")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save_asset_bytes(self, relative_path: str, content: bytes) -> str:
        """Write an ephemeral PDF, rendered PNG, or crop PNG strictly inside session/."""
        if not relative_path or "\\" in relative_path or relative_path.startswith("/"):
            raise ValueError("Invalid asset relative path")
        target = self.session_dir / relative_path
        if not _is_strictly_within(target, self.session_dir):
            raise ValueError("Path traversal outside session directory blocked")
        with self._lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        return relative_path.replace("\\", "/")

    def resolve_asset_path(self, relative_path: str) -> Path | None:
        """Resolve an ephemeral asset safely within session/ (blocks path traversal)."""
        if not relative_path or "\x00" in relative_path:
            return None
        target = self.session_dir / relative_path
        if not _is_strictly_within(target, self.session_dir):
            return None
        try:
            resolved = target.resolve()
            return resolved if resolved.is_file() else None
        except OSError:
            return None

    def _load_session_state(self) -> None:
        with self._lock:
            if not self.state_file.exists():
                return
            try:
                snap = _SessionSnapshot.model_validate_json(
                    self.state_file.read_text(encoding="utf-8")
                )
                self.cases = snap.cases
                self.unassigned_receipts = snap.unassigned_receipts
                self.active_case_id = snap.active_case_id
            except Exception:
                self.cases = {}
                self.unassigned_receipts = {}
                self.active_case_id = None

    def persist_session_state(self) -> None:
        with self._lock:
            self.session_dir.mkdir(parents=True, exist_ok=True)
            snap = _SessionSnapshot(
                active_case_id=self.active_case_id,
                cases=self.cases,
                unassigned_receipts=self.unassigned_receipts,
            )
            _atomic_write_text(self.state_file, snap.model_dump_json(indent=2))

    def upsert_case(self, case: InspectionCase) -> InspectionCase:
        with self._lock:
            case.updated_at = datetime.now(UTC)
            self.cases[case.case_id] = case
            if self.active_case_id is None:
                self.active_case_id = case.case_id
            self.persist_session_state()
            return case

    def upsert_unassigned_receipt(self, receipt: UnassignedReceipt) -> UnassignedReceipt:
        with self._lock:
            self.unassigned_receipts[receipt.receipt_id] = receipt
            self.persist_session_state()
            return receipt

    def wipe_case(self, case_id: str) -> bool:
        """Immediately delete one case's PDFs, renders, crops, and metadata from disk."""
        if not _SAFE_ID_RE.fullmatch(case_id or ""):
            return False
        cases_root = self.session_dir / "cases"
        cdir = cases_root / case_id
        if not _is_strictly_within(cdir, cases_root):
            return False
        with self._lock:
            existed = case_id in self.cases
            self.cases.pop(case_id, None)
            if self.active_case_id == case_id:
                self.active_case_id = next(iter(self.cases.keys()), None)
            if cdir.exists():
                shutil.rmtree(cdir, ignore_errors=True)
                existed = True
            self.persist_session_state()
            return existed

    def wipe_receipt(self, receipt_id: str) -> bool:
        if not _SAFE_ID_RE.fullmatch(receipt_id or ""):
            return False
        receipts_root = self.session_dir / "receipts"
        rdir = receipts_root / receipt_id
        if not _is_strictly_within(rdir, receipts_root):
            return False
        with self._lock:
            existed = receipt_id in self.unassigned_receipts
            self.unassigned_receipts.pop(receipt_id, None)
            if rdir.exists():
                shutil.rmtree(rdir, ignore_errors=True)
                existed = True
            self.persist_session_state()
            return existed

    def purge_all_session(self) -> int:
        """End Shift & Purge All: wipe every file in session/ while preserving config/."""
        with self._lock:
            removed_cases = len(self.cases) + len(self.unassigned_receipts)
            self.cases.clear()
            self.unassigned_receipts.clear()
            self.active_case_id = None
            # Retry unlinking state.json explicitly in case of brief AV/indexer lock (#52)
            for _ in range(4):
                if not self.state_file.exists():
                    break
                try:
                    self.state_file.unlink()
                    break
                except OSError:
                    time.sleep(0.05)
            if self.session_dir.exists():
                shutil.rmtree(self.session_dir, ignore_errors=True)
            self.session_dir.mkdir(parents=True, exist_ok=True)
            return removed_cases

    def purge_stale_items(
        self,
        max_age_hours: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Auto-purge cases, receipts, and stray session files older than max_age_hours."""
        hours = (
            max_age_hours
            if max_age_hours is not None
            else self.load_hub_config().session_retention_hours
        )
        ref_now = now or datetime.now(UTC)
        cutoff = ref_now - timedelta(hours=hours)

        purged_cases = 0
        with self._lock:
            case_items = list(self.cases.items())
        for cid, case in case_items:
            ts = case.updated_at if case.updated_at.tzinfo else case.updated_at.replace(tzinfo=UTC)
            if ts < cutoff:
                self.wipe_case(cid)
                purged_cases += 1

        purged_receipts = 0
        with self._lock:
            rec_items = list(self.unassigned_receipts.items())
        for rid, rec in rec_items:
            ts = rec.document.uploaded_at
            ts = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
            if ts < cutoff:
                self.wipe_receipt(rid)
                purged_receipts += 1

        # Sweep any orphaned files/folders inside session/ older than cutoff
        purged_orphans = 0
        cutoff_epoch = cutoff.timestamp()
        for sub_name in ("cases", "receipts"):
            sub = self.session_dir / sub_name
            if not sub.exists():
                continue
            try:
                entries = list(sub.iterdir())
            except OSError:
                continue
            for entry in entries:
                try:
                    with self._lock:
                        known = (
                            (sub_name == "cases" and entry.name in self.cases)
                            or (sub_name == "receipts" and entry.name in self.unassigned_receipts)
                        )
                    if not known and entry.stat().st_mtime < cutoff_epoch:
                        if entry.is_dir():
                            shutil.rmtree(entry, ignore_errors=True)
                        else:
                            entry.unlink(missing_ok=True)
                        purged_orphans += 1
                except OSError:
                    continue

        return {
            "purged_cases": purged_cases,
            "purged_receipts": purged_receipts,
            "purged_orphans": purged_orphans,
        }
