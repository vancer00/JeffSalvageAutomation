"""Ephemeral 24h session store & persistent non-PII config store (Issue #8)."""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from shared.schemas import InspectionCase, OfficerProfile, UnassignedReceipt

from .config import HubConfig, load_or_create_local_token, resolve_data_dir


class _SessionSnapshot(BaseModel):
    active_case_id: str | None = None
    cases: dict[str, InspectionCase] = Field(default_factory=dict)
    unassigned_receipts: dict[str, UnassignedReceipt] = Field(default_factory=dict)


class EphemeralSessionStore:
    """Manages strictly separated ephemeral session/ PII files and persistent config/ files."""

    def __init__(self, data_dir: Path | None = None) -> None:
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
        if self.officer_profile_path.exists():
            return OfficerProfile.model_validate_json(
                self.officer_profile_path.read_text(encoding="utf-8")
            )
        return OfficerProfile()

    def save_officer_profile(self, profile: OfficerProfile) -> OfficerProfile:
        self.officer_profile_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return profile

    def load_hub_config(self) -> HubConfig:
        if self.hub_config_path.exists():
            return HubConfig.model_validate_json(
                self.hub_config_path.read_text(encoding="utf-8")
            )
        return HubConfig()

    def save_hub_config(self, config: HubConfig) -> HubConfig:
        self.hub_config_path.write_text(config.model_dump_json(indent=2), encoding="utf-8")
        return config

    def load_portal_mappings(self) -> dict[str, Any]:
        if self.portal_mappings_path.exists():
            return json.loads(self.portal_mappings_path.read_text(encoding="utf-8"))
        return {"origin": "", "pages": {}}

    def save_portal_mappings(self, mappings: dict[str, Any]) -> dict[str, Any]:
        self.portal_mappings_path.write_text(json.dumps(mappings, indent=2), encoding="utf-8")
        return mappings

    # ------------------------------------------------------------------
    # Ephemeral nightly session storage (strictly under session/)
    # ------------------------------------------------------------------
    @property
    def state_file(self) -> Path:
        return self.session_dir / "state.json"

    def case_dir(self, case_id: str) -> Path:
        path = self.session_dir / "cases" / case_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def receipt_dir(self, receipt_id: str) -> Path:
        path = self.session_dir / "receipts" / receipt_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save_asset_bytes(self, relative_path: str, content: bytes) -> str:
        """Write an ephemeral PDF, rendered PNG, or crop PNG strictly inside session/."""
        target = (self.session_dir / relative_path).resolve()
        session_root = self.session_dir.resolve()
        if not str(target).startswith(str(session_root)):
            raise ValueError("Path traversal outside session directory blocked")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return relative_path.replace("\\", "/")

    def resolve_asset_path(self, relative_path: str) -> Path | None:
        """Resolve an ephemeral asset safely within session/ (blocks path traversal)."""
        target = (self.session_dir / relative_path).resolve()
        session_root = self.session_dir.resolve()
        if not str(target).startswith(str(session_root) + os.sep):
            return None
        return target if target.is_file() else None

    def _load_session_state(self) -> None:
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
        self.session_dir.mkdir(parents=True, exist_ok=True)
        snap = _SessionSnapshot(
            active_case_id=self.active_case_id,
            cases=self.cases,
            unassigned_receipts=self.unassigned_receipts,
        )
        self.state_file.write_text(snap.model_dump_json(indent=2), encoding="utf-8")

    def upsert_case(self, case: InspectionCase) -> InspectionCase:
        case.updated_at = datetime.now(UTC)
        self.cases[case.case_id] = case
        if self.active_case_id is None:
            self.active_case_id = case.case_id
        self.persist_session_state()
        return case

    def upsert_unassigned_receipt(self, receipt: UnassignedReceipt) -> UnassignedReceipt:
        self.unassigned_receipts[receipt.receipt_id] = receipt
        self.persist_session_state()
        return receipt

    def wipe_case(self, case_id: str) -> bool:
        """Immediately delete one case's PDFs, renders, crops, and metadata from disk."""
        existed = case_id in self.cases
        self.cases.pop(case_id, None)
        if self.active_case_id == case_id:
            self.active_case_id = next(iter(self.cases.keys()), None)
        cdir = self.session_dir / "cases" / case_id
        if cdir.exists():
            shutil.rmtree(cdir, ignore_errors=True)
            existed = True
        self.persist_session_state()
        return existed

    def wipe_receipt(self, receipt_id: str) -> bool:
        existed = receipt_id in self.unassigned_receipts
        self.unassigned_receipts.pop(receipt_id, None)
        rdir = self.session_dir / "receipts" / receipt_id
        if rdir.exists():
            shutil.rmtree(rdir, ignore_errors=True)
            existed = True
        self.persist_session_state()
        return existed

    def purge_all_session(self) -> int:
        """End Shift & Purge All: wipe every file in session/ while preserving config/."""
        removed_cases = len(self.cases) + len(self.unassigned_receipts)
        self.cases.clear()
        self.unassigned_receipts.clear()
        self.active_case_id = None
        if self.session_dir.exists():
            shutil.rmtree(self.session_dir, ignore_errors=True)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        return removed_cases

    def purge_stale_items(
        self,
        max_age_hours: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Auto-purge cases, receipts, and stray session files older than max_age_hours (24h)."""
        hours = (
            max_age_hours
            if max_age_hours is not None
            else self.load_hub_config().session_retention_hours
        )
        ref_now = now or datetime.now(UTC)
        cutoff = ref_now - timedelta(hours=hours)

        purged_cases = 0
        for cid, case in list(self.cases.items()):
            ts = case.updated_at if case.updated_at.tzinfo else case.updated_at.replace(tzinfo=UTC)
            if ts < cutoff:
                self.wipe_case(cid)
                purged_cases += 1

        purged_receipts = 0
        for rid, rec in list(self.unassigned_receipts.items()):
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
            for entry in list(sub.iterdir()):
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

        return {
            "purged_cases": purged_cases,
            "purged_receipts": purged_receipts,
            "purged_orphans": purged_orphans,
        }
