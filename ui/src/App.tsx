import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ackUpdateNotice,
  applyUpdate,
  assignReceipt,
  cancelQueuedExtraction,
  checkForUpdates,
  closeDesktopWindow,
  connectHubWebSocket,
  detectUiMode,
  enqueueBulkBatch,
  enqueueSingleCase,
  fetchHubState,
  fetchWindowState,
  mergeCases,
  minimizeDesktopWindow,
  patchCase,
  purgeSession,
  saveHubConfig,
  saveOfficerProfile,
  selectCase,
  startDesktopWindowDrag,
  startDesktopWindowResize,
  toggleMaximizeDesktopWindow,
  wakeServer,
  wipeCase
} from "./api";
import { DropZones } from "./components/DropZones";
import { OfficerProfileModal } from "./components/OfficerProfileModal";
import { PdfViewer } from "./components/PdfViewer";
import { SidePanelBridge } from "./components/SidePanelBridge";
import { StageAReview } from "./components/StageAReview";
import { StageBReview } from "./components/StageBReview";
import type {
  CropFocusTarget,
  ExtractionProgress,
  FieldCropMeta,
  GpuStatus,
  HubConfig,
  HubStateSnapshot,
  InspectionCase,
  OfficerProfile,
  PortalMappings,
  QueuedExtractionJob,
  ReceiptReconciliation,
  UnassignedReceipt,
  UpdateStatus
} from "./types";

const EXT_RELOAD_GUARD_KEY = "jeff_ext_reload_attempted_version";

function parseSemverTuple(raw: string | undefined): [number, number, number] | null {
  const m = (raw || "").trim().match(/^v?(\d+)\.(\d+)\.(\d+)$/i);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

function isNewerSemver(candidate: string | undefined, current: string | undefined): boolean {
  const a = parseSemverTuple(candidate);
  const b = parseSemverTuple(current);
  if (!a || !b) return false;
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] > b[i];
  }
  return false;
}

function formatBytesMb(bytes: number): string {
  if (!bytes || bytes <= 0) return "";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// Centralized app title so renaming later is a one-line change (#31)
const APP_TITLE = "JeffAutomation";

const EMPTY_PROFILE: OfficerProfile = {
  agency: "",
  rank: "",
  badge_number: "",
  svi_number: "",
  telephone_number: ""
};

const EMPTY_HUB_CONFIG: HubConfig = {
  worker_url: "http://192.168.1.100:47822",
  worker_auth_token: "",
  worker_mac_address: "",
  worker_broadcast_ip: "255.255.255.255",
  session_retention_hours: 168,
  date_formats: {
    records_inspection_date: "DD-MM-YYYY",
    physical_inspection_date: "DD-MM-YYYY",
    lein_ncic_check_date: "DD-MM-YYYY"
  }
};

function normalizeVin17(raw: string | undefined): string {
  if (!raw) return "";
  const cleaned = raw
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .replace(/O/g, "0")
    .replace(/I/g, "1")
    .replace(/Q/g, "0");
  return cleaned.length === 17 ? cleaned : "";
}

function getStageVins(c: InspectionCase): string[] {
  const out = new Set<string>();
  if (c.stage_a) {
    const v1 = normalizeVin17(c.stage_a.vin);
    const v2 = normalizeVin17(c.stage_a.mechanic_page3_vin);
    if (v1) out.add(v1);
    if (v2) out.add(v2);
  }
  if (c.stage_b) {
    const pub = normalizeVin17(c.stage_b.public_vin);
    if (pub) {
      out.add(pub);
    } else {
      for (const sec of [
        c.stage_b.federal_cert_label_vin,
        c.stage_b.unibody_secondary_vin,
        c.stage_b.frame_secondary_vin
      ]) {
        const sv = normalizeVin17(sec);
        if (sv) out.add(sv);
      }
    }
  }
  return Array.from(out);
}

const STAGE_B_FLAG_FIELDS = new Set([
  "control_number",
  "public_vin",
  "records_inspection_date",
  "physical_inspection_date",
  "lein_ncic_check_date"
]);

const RESIZE_EDGES = ["n", "s", "w", "e", "nw", "ne", "sw", "se"] as const;

const AppBrandIcon: React.FC = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" style={{ flexShrink: 0 }}>
    <rect x="1.5" y="1.5" width="21" height="21" rx="5" fill="#173776" stroke="#3b82f6" strokeWidth="1.2" />
    <path d="M6.5 4.8h6.8l3.2 3.2v11.2a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V5.8a1 1 0 0 1 1-1z" fill="#f8fafc" />
    <path d="M13.3 4.8v3.2h3.2z" fill="#bfdbfe" />
    <rect x="7.8" y="7.4" width="4.4" height="1.3" rx="0.6" fill="#2563eb" />
    <rect x="7.8" y="10.2" width="6.5" height="1.1" rx="0.5" fill="#64748b" />
    <rect x="7.8" y="12.5" width="6.5" height="1.1" rx="0.5" fill="#64748b" />
    <rect x="7.8" y="14.8" width="4.5" height="1.1" rx="0.5" fill="#64748b" />
    <circle cx="17.2" cy="17.3" r="4.4" fill="#16a34a" stroke="#173776" strokeWidth="1.2" />
    <path
      d="M15.3 17.4l1.3 1.3 2.5-2.7"
      fill="none"
      stroke="#ffffff"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

export const App: React.FC = () => {
  const mode = useMemo(() => detectUiMode(), []);
  const [wsConnected, setWsConnected] = useState(false);
  const [cases, setCases] = useState<InspectionCase[]>([]);
  const [activeCaseId, setActiveCaseId] = useState<string | null>(null);
  const [unassignedReceipts, setUnassignedReceipts] = useState<UnassignedReceipt[]>([]);
  const [reconciliations, setReconciliations] = useState<Record<string, ReceiptReconciliation>>({});
  const [gpuStatus, setGpuStatus] = useState<GpuStatus>("offline");
  const [profile, setProfile] = useState<OfficerProfile>(EMPTY_PROFILE);
  const [hubConfig, setHubConfig] = useState<HubConfig>(EMPTY_HUB_CONFIG);
  const [portalMappings, setPortalMappings] = useState<PortalMappings>({ origin: "", pages: {} });
  const [extractionQueue, setExtractionQueue] = useState<QueuedExtractionJob[]>([]);
  const [extractionProgress, setExtractionProgress] = useState<ExtractionProgress>({
    active: false,
    step: "",
    progress: 0
  });
  const [completionToast, setCompletionToast] = useState<string>("");
  const toastTimerRef = useRef<number | null>(null);
  const dragOriginRef = useRef<{ x: number; y: number } | null>(null);
  const [focusTarget, setFocusTarget] = useState<CropFocusTarget | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showUpdateModal, setShowUpdateModal] = useState(false);
  const [pendingConfirm, setPendingConfirm] = useState<
    | { kind: "wipe_case"; caseId: string; label: string }
    | { kind: "end_shift" }
    | null
  >(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [wakingServer, setWakingServer] = useState(false);
  const [appVersion, setAppVersion] = useState<string>("");
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus | null>(null);
  const [extReloadDismissed, setExtReloadDismissed] = useState(false);
  const noticeHandledRef = useRef<string>("");
  const [forceMappingMode, setForceMappingMode] = useState(false);
  const [detectedPage, setDetectedPage] = useState<string>("");
  const [viewedStage, setViewedStage] = useState<"stage_a" | "stage_b">("stage_a");
  const [mergingCases, setMergingCases] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string>("");
  const [hubDisconnected, setHubDisconnected] = useState<boolean>(false);
  const [windowMaximized, setWindowMaximized] = useState(false);
  const [desktopControls, setDesktopControls] = useState<boolean>(mode === "desktop");

  const pendingPatchesRef = useRef<
    Record<
      string,
      {
        stageKey: "stage_a" | "stage_b";
        patch: Record<string, unknown>;
        timer: number | null;
      }
    >
  >({});
  const inFlightPatchesRef = useRef<Set<string>>(new Set());

  const cancelPendingPatch = (caseId?: string) => {
    if (caseId) {
      const entry = pendingPatchesRef.current[caseId];
      if (entry?.timer !== null && entry?.timer !== undefined) {
        window.clearTimeout(entry.timer);
      }
      delete pendingPatchesRef.current[caseId];
      return;
    }
    for (const entry of Object.values(pendingPatchesRef.current)) {
      if (entry.timer !== null) window.clearTimeout(entry.timer);
    }
    pendingPatchesRef.current = {};
  };

  const flushCasePatch = async (caseId: string) => {
    const entry = pendingPatchesRef.current[caseId];
    if (!entry) return;
    if (entry.timer !== null) {
      window.clearTimeout(entry.timer);
      entry.timer = null;
    }
    if (inFlightPatchesRef.current.has(caseId)) {
      // Reschedule slightly so queued edits flush strictly in order
      entry.timer = window.setTimeout(() => {
        void flushCasePatch(caseId);
      }, 120);
      return;
    }
    const { stageKey, patch } = entry;
    delete pendingPatchesRef.current[caseId];
    inFlightPatchesRef.current.add(caseId);
    try {
      await patchCase(caseId, { [stageKey]: patch });
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to save edit");
    } finally {
      inFlightPatchesRef.current.delete(caseId);
      if (pendingPatchesRef.current[caseId]) {
        void flushCasePatch(caseId);
      }
    }
  };

  const showToast = (msg: string) => {
    setCompletionToast(msg);
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setCompletionToast(""), 4500);
  };

  const applyUpdateStatus = (next: UpdateStatus | undefined) => {
    if (!next) return;
    setUpdateStatus(next);
    if (next.current_version) setAppVersion(next.current_version);
    const noticeKey = `${next.just_updated_from}|${next.last_error}|${next.current_version}`;
    if (mode === "desktop" && noticeKey !== "||" && noticeHandledRef.current !== noticeKey) {
      if (next.just_updated_from) {
        noticeHandledRef.current = noticeKey;
        showToast(`Updated from v${next.just_updated_from} to v${next.current_version}!`);
        void ackUpdateNotice().catch(() => {});
      } else if (next.last_error) {
        noticeHandledRef.current = noticeKey;
        setErrorBanner(next.last_error);
        void ackUpdateNotice().catch(() => {});
      }
    }
  };

  const applySnapshot = (snap: HubStateSnapshot) => {
    if (snap.app_version) setAppVersion(snap.app_version);
    if (snap.update_status) applyUpdateStatus(snap.update_status);
    setCases(snap.cases ?? []);
    setActiveCaseId(snap.active_case_id ?? snap.cases?.[0]?.case_id ?? null);
    setUnassignedReceipts(snap.unassigned_receipts ?? []);
    if (snap.reconciliations) setReconciliations(snap.reconciliations);
    setExtractionQueue(snap.extraction_queue ?? []);
    setGpuStatus(snap.gpu_status ?? "offline");
    if (snap.officer_profile) setProfile(snap.officer_profile);
    if (snap.hub_config) setHubConfig({ ...EMPTY_HUB_CONFIG, ...snap.hub_config });
    if (snap.portal_mappings) setPortalMappings(snap.portal_mappings);
  };

  useEffect(() => {
    void fetchHubState()
      .then((snap) => {
        setHubDisconnected(false);
        applySnapshot(snap);
      })
      .catch(() => setHubDisconnected(true));

    if (mode === "desktop") {
      void fetchWindowState()
        .then((st) => {
          setDesktopControls(Boolean(st.desktop_controls));
          setWindowMaximized(Boolean(st.maximized));
        })
        .catch(() => {});
    }

    const disconnect = connectHubWebSocket(
      (event) => {
        setHubDisconnected(false);
        const p = event.payload;
        if (event.type === "state_snapshot") {
          applySnapshot(p as unknown as HubStateSnapshot);
        } else if (event.type === "queue_updated") {
          setCases((p.cases as InspectionCase[]) ?? []);
          setActiveCaseId((p.active_case_id as string | null) ?? null);
          setUnassignedReceipts((p.unassigned_receipts as UnassignedReceipt[]) ?? []);
          if (p.reconciliations) {
            setReconciliations(p.reconciliations as Record<string, ReceiptReconciliation>);
          }
        } else if (event.type === "extraction_queue_updated") {
          setExtractionQueue((p.extraction_queue as QueuedExtractionJob[]) ?? []);
        } else if (event.type === "extraction_job_completed") {
          showToast(String(p.message || "Extraction complete — case ready to review."));
        } else if (event.type === "extraction_job_failed") {
          setErrorBanner(String(p.error || "Extraction failed"));
        } else if (event.type === "case_extraction_progress") {
          const isActive = p.active !== false;
          const step = String(p.step || "Extracting document...");
          const progress = Number(p.progress ?? 0);
          setExtractionProgress({ active: isActive, step, progress });
        } else if (event.type === "case_updated" && p.case) {
          const updated = p.case as InspectionCase;
          const hasLocalEdits =
            Boolean(pendingPatchesRef.current[updated.case_id]) ||
            inFlightPatchesRef.current.has(updated.case_id);
          setCases((prev) =>
            prev.map((c) => {
              if (c.case_id !== updated.case_id) return c;
              if (hasLocalEdits) {
                // Keep user's in-progress draft fields so typing never jumps the cursor (#56)
                return {
                  ...c,
                  documents: updated.documents,
                  stage_a: c.stage_a ?? updated.stage_a,
                  stage_b: c.stage_b ?? updated.stage_b,
                  flags: updated.flags,
                  status: updated.status,
                  crops: updated.crops,
                  updated_at: updated.updated_at
                };
              }
              return updated;
            })
          );
          if (p.reconciliation) {
            setReconciliations((prev) => ({
              ...prev,
              [updated.case_id]: p.reconciliation as ReceiptReconciliation
            }));
          }
        } else if (event.type === "active_case_changed") {
          setActiveCaseId((p.active_case_id as string | null) ?? null);
          setFocusTarget(null);
        } else if (event.type === "unassigned_receipts_updated") {
          setUnassignedReceipts((p.unassigned_receipts as UnassignedReceipt[]) ?? []);
        } else if (event.type === "gpu_status_changed") {
          setGpuStatus(p.gpu_status as GpuStatus);
        } else if (event.type === "update_status_changed" && p.update_status) {
          applyUpdateStatus(p.update_status as UpdateStatus);
        } else if (event.type === "profile_updated" && p.officer_profile) {
          setProfile(p.officer_profile as OfficerProfile);
        } else if (event.type === "hub_config_updated" && p.hub_config) {
          setHubConfig({ ...EMPTY_HUB_CONFIG, ...(p.hub_config as HubConfig) });
        } else if (event.type === "mappings_updated" && p.portal_mappings) {
          setPortalMappings(p.portal_mappings as PortalMappings);
        } else if (event.type === "session_purged") {
          cancelPendingPatch();
          setCases([]);
          setUnassignedReceipts([]);
          setReconciliations({});
          setExtractionQueue([]);
          setExtractionProgress({ active: false, step: "", progress: 0 });
          setActiveCaseId(null);
          setFocusTarget(null);
        }
      },
      (connected) => {
        setWsConnected(connected);
        if (connected) setHubDisconnected(false);
        else setHubDisconnected(true);
      }
    );

    return () => {
      disconnect();
      cancelPendingPatch();
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    };
  }, [mode]);

  const activeIndex = cases.findIndex((c) => c.case_id === activeCaseId);
  const activeCase = activeIndex >= 0 ? cases[activeIndex] : (cases[0] ?? null);
  const stageACases = useMemo(() => cases.filter((c) => Boolean(c.stage_a)), [cases]);
  const activeHasBothStages = Boolean(activeCase?.stage_a && activeCase?.stage_b);
  const effectiveStage: "stage_a" | "stage_b" = activeCase
    ? activeHasBothStages
      ? viewedStage
      : activeCase.stage_a
        ? "stage_a"
        : "stage_b"
    : "stage_a";

  // Keep viewedStage aligned when selecting a case or when TR-13B auto-links onto an active case
  const lastCaseStageKeyRef = useRef<string>("");
  useEffect(() => {
    if (!activeCase) {
      lastCaseStageKeyRef.current = "";
      return;
    }
    const sig = `${activeCase.case_id}|${Boolean(activeCase.stage_a)}|${Boolean(activeCase.stage_b)}`;
    if (lastCaseStageKeyRef.current !== sig) {
      lastCaseStageKeyRef.current = sig;
      setViewedStage(activeCase.stage);
    }
  }, [activeCase]);

  const matchingMergeCandidate = useMemo(() => {
    if (!activeCase) return null;
    const isOnlyA = Boolean(activeCase.stage_a && !activeCase.stage_b);
    const isOnlyB = Boolean(activeCase.stage_b && !activeCase.stage_a);
    if (!isOnlyA && !isOnlyB) return null;
    const myVins = new Set(getStageVins(activeCase));
    if (myVins.size === 0) return null;
    const matches = cases.filter((other) => {
      if (other.case_id === activeCase.case_id) return false;
      if (isOnlyA && !(other.stage_b && !other.stage_a)) return false;
      if (isOnlyB && !(other.stage_a && !other.stage_b)) return false;
      return getStageVins(other).some((v) => myVins.has(v));
    });
    if (matches.length !== 1) return null;
    const sharedVin =
      getStageVins(matches[0]).find((v) => myVins.has(v)) ?? Array.from(myVins)[0];
    return { candidate: matches[0], vin: sharedVin };
  }, [activeCase, cases]);

  const handleToggleMaximize = async () => {
    try {
      const res = await toggleMaximizeDesktopWindow();
      setWindowMaximized(Boolean(res.maximized));
    } catch {
      // Ignore outside native desktop host
    }
  };

  const handleUploadSingle = async (files: File[]) => {
    setErrorBanner("");
    try {
      const res = await enqueueSingleCase(files);
      setExtractionQueue(res.extraction_queue ?? []);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to queue vehicle case");
    }
  };

  const handleUploadBulk = async (files: File[]) => {
    setErrorBanner("");
    try {
      const res = await enqueueBulkBatch(files);
      setExtractionQueue(res.extraction_queue ?? []);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to queue bulk batch");
    }
  };

  const handleCancelQueuedJob = async (jobId: string) => {
    try {
      const res = await cancelQueuedExtraction(jobId);
      setExtractionQueue(res.extraction_queue ?? []);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Could not cancel queued job");
    }
  };

  const handlePatchStage = (key: "stage_a" | "stage_b", patch: Record<string, unknown>) => {
    if (!activeCase) return;
    const cid = activeCase.case_id;
    setCases((prev) =>
      prev.map((c) =>
        c.case_id === cid
          ? {
              ...c,
              [key]: { ...((c[key] as unknown as Record<string, unknown>) ?? {}), ...patch }
            }
          : c
      )
    );
    const existing = pendingPatchesRef.current[cid];
    if (existing && existing.stageKey !== key) {
      // Flush edits for the previous stage before switching stageKey so nothing gets dropped
      void flushCasePatch(cid);
    } else if (existing?.timer !== null && existing?.timer !== undefined) {
      window.clearTimeout(existing.timer);
    }
    const mergedPatch =
      existing && existing.stageKey === key ? { ...existing.patch, ...patch } : { ...patch };
    const timer = window.setTimeout(() => {
      void flushCasePatch(cid);
    }, 220);
    pendingPatchesRef.current[cid] = { stageKey: key, patch: mergedPatch, timer };
  };

  const handleSwitchStage = (nextStage: "stage_a" | "stage_b") => {
    if (!activeCase) return;
    if (pendingPatchesRef.current[activeCase.case_id]) {
      void flushCasePatch(activeCase.case_id);
    }
    setViewedStage(nextStage);
    if (mode === "desktop") {
      const targetDoc = activeCase.documents.find((d) =>
        nextStage === "stage_a" ? d.kind.startsWith("TR-13A") : d.kind === "TR-13B"
      );
      if (targetDoc) {
        setFocusTarget({
          documentId: targetDoc.document_id,
          pageIndex: 0,
          label: nextStage === "stage_a" ? "TR-13A" : "TR-13B",
          nonce: Date.now()
        });
      }
    }
  };

  const handleMergeMatchingCases = async () => {
    if (!activeCase || !matchingMergeCandidate || mergingCases) return;
    setMergingCases(true);
    setErrorBanner("");
    try {
      await flushCasePatch(activeCase.case_id);
      await flushCasePatch(matchingMergeCandidate.candidate.case_id);
      const merged = await mergeCases(activeCase.case_id, matchingMergeCandidate.candidate.case_id);
      showToast(`Grouped into ${merged.display_label || merged.case_id} (TR-13A + B).`);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to group matching cases.");
    } finally {
      setMergingCases(false);
    }
  };

  const handleSelectCase = (caseId: string) => {
    if (activeCase && activeCase.case_id !== caseId) {
      void flushCasePatch(activeCase.case_id);
    }
    void selectCase(caseId);
  };

  const handleStepCase = (delta: number) => {
    if (!cases.length) return;
    const nextIdx = Math.max(
      0,
      Math.min(cases.length - 1, (activeIndex >= 0 ? activeIndex : 0) + delta)
    );
    const next = cases[nextIdx];
    if (next) handleSelectCase(next.case_id);
  };

  useEffect(() => {
    if (!pendingConfirm) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape" && !confirmBusy) {
        setPendingConfirm(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingConfirm, confirmBusy]);

  const handleEndShift = () => {
    setPendingConfirm({ kind: "end_shift" });
  };

  const handleConfirmAction = async () => {
    if (!pendingConfirm || confirmBusy) return;
    setConfirmBusy(true);
    setErrorBanner("");
    try {
      if (pendingConfirm.kind === "wipe_case") {
        cancelPendingPatch(pendingConfirm.caseId);
        await wipeCase(pendingConfirm.caseId);
      } else {
        cancelPendingPatch();
        await purgeSession();
      }
      setPendingConfirm(null);
    } catch (err) {
      setErrorBanner(
        err instanceof Error
          ? err.message
          : pendingConfirm.kind === "wipe_case"
            ? "Failed to wipe case"
            : "Failed to purge local shift files"
      );
      setPendingConfirm(null);
    } finally {
      setConfirmBusy(false);
    }
  };

  const handleApplyUpdate = async () => {
    setErrorBanner("");
    try {
      const res = await applyUpdate();
      setUpdateStatus(res);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to start update");
      void checkForUpdates().then(setUpdateStatus).catch(() => {});
    }
  };

  const handleReloadExtension = () => {
    try {
      if (appVersion) {
        window.localStorage.setItem(EXT_RELOAD_GUARD_KEY, appVersion);
      }
    } catch {
      // Ignore storage errors
    }
    window.chrome?.runtime?.reload?.();
  };

  const handleFocusCrop =
    mode === "desktop"
      ? (crop: FieldCropMeta, label: string) => {
          setFocusTarget({
            documentId: crop.document_id,
            pageIndex: crop.page_index,
            bbox: crop.bbox,
            label,
            nonce: Date.now()
          });
        }
      : undefined;

  const handleJumpToDocument =
    mode === "desktop"
      ? (documentId: string, pageIndex: number, label: string) => {
          setFocusTarget({
            documentId,
            pageIndex: Math.max(0, pageIndex || 0),
            label,
            nonce: Date.now()
          });
        }
      : undefined;

  const handleWakeServer = async () => {
    if (wakingServer || gpuStatus === "waking") return;
    setWakingServer(true);
    setErrorBanner("");
    try {
      const res = await wakeServer();
      if (res.ok) {
        showToast(res.message || "4080 server connected.");
      } else {
        setErrorBanner(res.message || "Could not reach 4080 server.");
      }
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to wake/reconnect to 4080 server.");
    } finally {
      setWakingServer(false);
    }
  };

  const serverPillClass =
    gpuStatus === "ready" || gpuStatus === "busy"
      ? "pill-ready"
      : gpuStatus === "waking" || wakingServer
        ? "pill-waking"
        : "pill-disconnected";
  const serverPillLabel =
    gpuStatus === "ready"
      ? "Server Connected"
      : gpuStatus === "busy"
        ? "Server Busy"
        : gpuStatus === "waking" || wakingServer
          ? "Waking Server..."
          : "Server Disconnected · Retry";

  const isUpdating =
    updateStatus?.state === "downloading" ||
    updateStatus?.state === "verifying" ||
    updateStatus?.state === "applying";
  const updateAvailable = updateStatus?.state === "available" && Boolean(updateStatus.latest_version);
  const updatePct = Math.max(4, Math.min(100, Math.round((updateStatus?.progress || 0) * 100)));

  const extManifestVersion =
    mode === "sidepanel" ? window.chrome?.runtime?.getManifest?.()?.version : undefined;
  const extReloadLoopBlocked = (() => {
    if (!appVersion) return false;
    try {
      return window.localStorage.getItem(EXT_RELOAD_GUARD_KEY) === appVersion;
    } catch {
      return false;
    }
  })();
  const showExtensionReloadBanner =
    mode === "sidepanel" &&
    !extReloadDismissed &&
    !extReloadLoopBlocked &&
    Boolean(window.chrome?.runtime?.reload) &&
    isNewerSemver(appVersion, extManifestVersion);

  const activeQueueJob = extractionQueue.find((j) => j.status === "extracting") ?? extractionQueue[0] ?? null;
  const pendingQueueCount = extractionQueue.filter((j) => j.status === "queued").length;
  const showExtractionBanner = extractionQueue.length > 0 || extractionProgress.active;
  const rawProgress = activeQueueJob ? activeQueueJob.progress : extractionProgress.progress;
  const pct = Math.max(8, Math.min(100, Math.round((rawProgress || 0.1) * 100)));

  const queueList = (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <strong>Shift Queue ({cases.length})</strong>
        {cases.length > 0 && (
          <div style={{ display: "flex", gap: 4 }}>
            <button type="button" disabled={activeIndex <= 0} onClick={() => handleStepCase(-1)}>
              Prev
            </button>
            <button
              type="button"
              disabled={activeIndex < 0 || activeIndex >= cases.length - 1}
              onClick={() => handleStepCase(1)}
            >
              Next
            </button>
          </div>
        )}
      </div>

      {cases.length === 0 ? (
        <div className="muted">
          {mode === "desktop"
            ? "Queue is empty. Drop PDFs above to start your shift."
            : "No scanned cases in queue yet. Drop & review PDFs in the Desktop App — cases appear here automatically."}
        </div>
      ) : (
        cases.map((c) => {
          const isActive = activeCase?.case_id === c.case_id;
          const unresolvedCount = c.flags.filter((f) => !f.resolved).length;
          return (
            <div
              key={c.case_id}
              className={`queue-item ${isActive ? "active" : ""}`}
              onClick={() => handleSelectCase(c.case_id)}
              onDragOver={mode === "desktop" ? (e) => e.preventDefault() : undefined}
              onDrop={
                mode === "desktop"
                  ? (e) => {
                      const rid = e.dataTransfer.getData("text/receipt-id");
                      if (rid && Boolean(c.stage_a)) {
                        e.preventDefault();
                        void assignReceipt(c.case_id, rid);
                      }
                    }
                  : undefined
              }
            >
              <div className="queue-item-header">
                <span
                  className={`pill ${
                    c.stage_a && c.stage_b
                      ? "pill-stage-ab"
                      : c.stage === "stage_a"
                        ? "pill-stage-a"
                        : "pill-stage-b"
                  }`}
                >
                  {c.stage_a && c.stage_b
                    ? "TR-13A + B"
                    : c.stage === "stage_a"
                      ? "TR-13A"
                      : "TR-13B"}
                </span>
                {unresolvedCount > 0 ? (
                  <span className="pill pill-waking">{unresolvedCount} flag(s)</span>
                ) : (
                  <span className="pill pill-ready">
                    {c.status === "submitted" ? "Done" : "Ready"}
                  </span>
                )}
              </div>
              <div style={{ fontWeight: 600, fontSize: 12 }}>{c.display_label || c.case_id}</div>
              <div className="muted">{c.documents.length} PDF(s)</div>
            </div>
          );
        })
      )}
    </div>
  );

  const stageAFlagCount = activeCase
    ? activeCase.flags.filter((f) => !f.resolved && !STAGE_B_FLAG_FIELDS.has(f.field)).length
    : 0;
  const stageBFlagCount = activeCase
    ? activeCase.flags.filter((f) => !f.resolved && STAGE_B_FLAG_FIELDS.has(f.field)).length
    : 0;

  const reviewPanel = activeCase ? (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
        <div>
          <span
            className={`pill ${
              activeHasBothStages
                ? "pill-stage-ab"
                : effectiveStage === "stage_a"
                  ? "pill-stage-a"
                  : "pill-stage-b"
            }`}
          >
            {activeHasBothStages
              ? "TR-13A + B"
              : effectiveStage === "stage_a"
                ? "Stage A (TR-13A)"
                : "Stage B (TR-13B)"}
          </span>{" "}
          <strong>{activeCase.display_label}</strong>
        </div>
        <button
          type="button"
          className="danger"
          onClick={() => {
            setPendingConfirm({
              kind: "wipe_case",
              caseId: activeCase.case_id,
              label: activeCase.display_label || activeCase.case_id
            });
          }}
        >
          Wipe Case
        </button>
      </div>

      {matchingMergeCandidate && (
        <div className="merge-banner" role="status">
          <span>
            Matching{" "}
            <strong>
              {matchingMergeCandidate.candidate.stage_b ? "Stage B (TR-13B)" : "Stage A (TR-13A)"}
            </strong>{" "}
            case found for VIN{" "}
            <strong className="mono">...{matchingMergeCandidate.vin.slice(-6)}</strong>
          </span>
          <button
            type="button"
            className="primary"
            disabled={mergingCases}
            onClick={() => void handleMergeMatchingCases()}
          >
            {mergingCases ? "Grouping..." : "Group Together"}
          </button>
        </div>
      )}

      {activeHasBothStages && (
        <div className="stage-switcher" role="tablist" aria-label="Inspection stage switcher">
          <button
            type="button"
            role="tab"
            aria-selected={effectiveStage === "stage_a"}
            className={`stage-switch-btn ${effectiveStage === "stage_a" ? "active-a" : ""}`}
            onClick={() => handleSwitchStage("stage_a")}
          >
            <span>Stage A (TR-13A)</span>
            {stageAFlagCount > 0 && <span className="pill pill-waking">{stageAFlagCount}</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={effectiveStage === "stage_b"}
            className={`stage-switch-btn ${effectiveStage === "stage_b" ? "active-b" : ""}`}
            onClick={() => handleSwitchStage("stage_b")}
          >
            <span>Stage B (TR-13B)</span>
            {stageBFlagCount > 0 && <span className="pill pill-waking">{stageBFlagCount}</span>}
          </button>
        </div>
      )}

      {effectiveStage === "stage_a" && activeCase.stage_a && (
        <StageAReview
          key={`${activeCase.case_id}-a`}
          caseData={activeCase}
          profile={profile}
          reconciliation={reconciliations[activeCase.case_id] ?? null}
          activePortalPage={detectedPage}
          onPatchStageA={(patch) => void handlePatchStage("stage_a", patch)}
          onFocusCrop={handleFocusCrop}
          onJumpToDocument={handleJumpToDocument}
        />
      )}

      {effectiveStage === "stage_b" && activeCase.stage_b && (
        <StageBReview
          key={`${activeCase.case_id}-b`}
          caseData={activeCase}
          profile={profile}
          hubConfig={hubConfig}
          activePortalPage={detectedPage}
          onPatchStageB={(patch) => void handlePatchStage("stage_b", patch)}
          onFocusCrop={handleFocusCrop}
        />
      )}
    </div>
  ) : (
    <div className="card card-alt" style={{ padding: 20, textAlign: "center" }}>
      <strong>No active vehicle selected</strong>
      <div className="muted" style={{ marginTop: 4 }}>
        {mode === "desktop"
          ? "Drop a TR-13A packet (or TR-13B form) above — both the Desktop App and Chrome/Edge Side Panel stay synced instantaneously over localhost."
          : "Scan or drop packets in the JeffAutomation Desktop App — reviewed cases appear here ready to flip through and fill."}
      </div>
    </div>
  );

  return (
    <div className={`app-shell ${mode === "sidepanel" ? "mode-sidepanel" : "mode-desktop"}`}>
      {mode === "desktop" && desktopControls && !windowMaximized && (
        <>
          {RESIZE_EDGES.map((edge) => (
            <div
              key={edge}
              className={`resize-edge resize-edge-${edge}`}
              onMouseDown={(e) => {
                if (e.button === 0) {
                  e.preventDefault();
                  void startDesktopWindowResize(edge);
                }
              }}
            />
          ))}
        </>
      )}

      <header className="topbar">
        <div
          className="topbar-drag-area"
          onMouseDown={(e) => {
            if (mode === "desktop" && e.button === 0 && e.detail === 1) {
              dragOriginRef.current = { x: e.clientX, y: e.clientY };
            }
          }}
          onMouseMove={(e) => {
            const origin = dragOriginRef.current;
            if (!origin || mode !== "desktop") return;
            if ((e.buttons & 1) === 0) {
              dragOriginRef.current = null;
              return;
            }
            if (Math.hypot(e.clientX - origin.x, e.clientY - origin.y) >= 4) {
              dragOriginRef.current = null;
              void startDesktopWindowDrag();
            }
          }}
          onMouseUp={() => {
            dragOriginRef.current = null;
          }}
          onMouseLeave={() => {
            dragOriginRef.current = null;
          }}
          onDoubleClick={() => {
            dragOriginRef.current = null;
            if (mode === "desktop") void handleToggleMaximize();
          }}
        >
          <div className="topbar-brand">
            <AppBrandIcon />
            <span>{APP_TITLE}</span>
          </div>
          {cases.length > 0 && (
            <span className="topbar-case-counter">
              Case {Math.max(1, activeIndex + 1)} of {cases.length}
            </span>
          )}
        </div>

        <div className="topbar-controls">
          {gpuStatus === "ready" || gpuStatus === "busy" ? (
            <span className={`pill ${serverPillClass}`}>
              <span className="dot" />
              {serverPillLabel}
            </span>
          ) : (
            <button
              type="button"
              className={`pill pill-btn ${serverPillClass}`}
              disabled={wakingServer || gpuStatus === "waking"}
              title="Click to wake / reconnect to the 4080 server"
              onClick={() => void handleWakeServer()}
            >
              <span className="dot" />
              {serverPillLabel}
            </button>
          )}
          {mode === "desktop" && (
            <span className={`pill ${wsConnected ? "pill-ready" : "pill-waking"}`}>
              {wsConnected ? "Hub Synced" : "Reconnecting..."}
            </span>
          )}
          {mode === "desktop" && (updateAvailable || isUpdating) && (
            <button
              type="button"
              className="update-pill-btn"
              disabled={isUpdating}
              title={updateStatus?.notes || `Update available: v${updateStatus?.latest_version}`}
              onClick={() => setShowUpdateModal(true)}
            >
              <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true">
                <path
                  d="M8 2v7.5m0 0L4.8 6.3M8 9.5l3.2-3.2M3 12.5h10"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span>
                {isUpdating
                  ? `Updating ${updatePct}%`
                  : `Update v${updateStatus?.latest_version}`}
              </span>
            </button>
          )}
          <button type="button" onClick={() => setShowSettings(true)}>
            {mode === "desktop" ? "Officer Profile" : "Settings"}
          </button>
          {mode === "desktop" && (
            <button type="button" className="danger" onClick={handleEndShift}>
              End Shift &amp; Purge
            </button>
          )}

          {mode === "desktop" && desktopControls && (
            <div className="window-controls" aria-label="Window controls">
              <button
                type="button"
                className="win-ctrl-btn"
                title="Minimize"
                aria-label="Minimize window"
                onClick={() => void minimizeDesktopWindow()}
              >
                <svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true">
                  <line x1="2" y1="6.5" x2="10" y2="6.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
              </button>
              <button
                type="button"
                className="win-ctrl-btn"
                title={windowMaximized ? "Restore" : "Maximize"}
                aria-label={windowMaximized ? "Restore window" : "Maximize window"}
                onClick={() => void handleToggleMaximize()}
              >
                {windowMaximized ? (
                  <svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true">
                    <rect x="2" y="3.8" width="6.2" height="6.2" rx="1" fill="none" stroke="currentColor" strokeWidth="1.4" />
                    <path d="M4.2 3.8V2.5a1 1 0 0 1 1-1h4.3a1 1 0 0 1 1 1v4.3a1 1 0 0 1-1 1H8.2" fill="none" stroke="currentColor" strokeWidth="1.4" />
                  </svg>
                ) : (
                  <svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true">
                    <rect x="2" y="2" width="8" height="8" rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" />
                  </svg>
                )}
              </button>
              <button
                type="button"
                className="win-ctrl-btn win-ctrl-close"
                title="Minimize to System Tray"
                aria-label="Close window to system tray"
                onClick={() => void closeDesktopWindow()}
              >
                <svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true">
                  <line x1="2.5" y1="2.5" x2="9.5" y2="9.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  <line x1="9.5" y1="2.5" x2="2.5" y2="9.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                </svg>
              </button>
            </div>
          )}
        </div>
      </header>

      {mode === "desktop" && isUpdating && updateStatus && (
        <div className="extraction-banner" role="status" aria-live="polite">
          <div className="extraction-banner-row">
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="spinner" />
              <span>{updateStatus.message || `Updating to v${updateStatus.latest_version}...`}</span>
            </div>
            <span>{updatePct}%</span>
          </div>
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${updatePct}%` }} />
          </div>
        </div>
      )}

      {showExtensionReloadBanner && (
        <div className="update-ext-banner" role="status">
          <div>
            <strong>Extension Update Ready (v{appVersion})</strong>
            <div className="muted">Click the toolbar icon if the panel closes after reloading.</div>
          </div>
          <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
            <button type="button" className="primary" onClick={handleReloadExtension}>
              Reload
            </button>
            <button type="button" onClick={() => setExtReloadDismissed(true)}>
              Later
            </button>
          </div>
        </div>
      )}

      {showExtractionBanner && (
        <div className="extraction-banner" role="status" aria-live="polite">
          <div className="extraction-banner-row">
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="spinner" />
              <span>
                {gpuStatus === "waking"
                  ? "Waking extraction server via Wake-on-LAN..."
                  : activeQueueJob?.step || extractionProgress.step || "Extracting documents on server..."}
              </span>
              {pendingQueueCount > 0 && (
                <span className="extraction-queue-pill">
                  +{pendingQueueCount} more queued
                </span>
              )}
            </div>
            <span>{pct}%</span>
          </div>
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${pct}%` }} />
          </div>
        </div>
      )}

      {completionToast && (
        <div className="toast-success" role="status">
          <span>✓ {completionToast}</span>
          <button
            type="button"
            style={{ fontSize: 10, padding: "1px 6px" }}
            onClick={() => setCompletionToast("")}
          >
            Dismiss
          </button>
        </div>
      )}

      {hubDisconnected && (
        <div className="flag-box flag-warning" style={{ borderRadius: 0 }}>
          Waiting for JeffAutomation Local Hub (127.0.0.1:47821)...
        </div>
      )}

      {errorBanner && (
        <div
          className="flag-box flag-error"
          style={{
            borderRadius: 0,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8
          }}
        >
          <span>{errorBanner}</span>
          <button
            type="button"
            style={{ fontSize: 10, padding: "2px 6px", flexShrink: 0 }}
            onClick={() => setErrorBanner("")}
          >
            Dismiss
          </button>
        </div>
      )}

      {mode === "desktop" ? (
        <main className="workspace-desktop">
          <section className="pane">
            <DropZones
              extractionQueue={extractionQueue}
              onUploadSingleCase={(files) => void handleUploadSingle(files)}
              onUploadBulkBatch={(files) => void handleUploadBulk(files)}
              onCancelQueuedJob={(jobId) => void handleCancelQueuedJob(jobId)}
              unassignedReceipts={unassignedReceipts}
              stageACases={stageACases}
              onAssignReceipt={(cid, rid) => void assignReceipt(cid, rid)}
            />
            {queueList}
          </section>

          <section className="pane">
            <PdfViewer
              key={activeCase?.case_id ?? "empty"}
              documents={activeCase?.documents ?? []}
              focusTarget={focusTarget}
              onClearFocus={() => setFocusTarget(null)}
            />
          </section>

          <section className="pane">{reviewPanel}</section>
        </main>
      ) : (
        <main className="workspace-sidepanel">
          <SidePanelBridge
            activeCase={activeCase}
            activeStage={effectiveStage}
            onStageChange={(st) => setViewedStage(st)}
            portalMappings={portalMappings}
            forceMappingMode={forceMappingMode}
            onMappingModeChange={setForceMappingMode}
            onDetectedPageChange={setDetectedPage}
            onMappingsUpdated={setPortalMappings}
          />
          {queueList}
          <div className="card">{reviewPanel}</div>
        </main>
      )}

      {showUpdateModal && updateStatus && mode === "desktop" && (
        <div className="modal-backdrop" onClick={() => !isUpdating && setShowUpdateModal(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0 }}>
                Update Available: v{updateStatus.current_version} → v{updateStatus.latest_version}
              </h3>
              {updateStatus.size_bytes > 0 && (
                <span className="muted">{formatBytesMb(updateStatus.size_bytes)} (LAN)</span>
              )}
            </div>

            {updateStatus.notes ? (
              <div className="card card-alt" style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>
                {updateStatus.notes}
              </div>
            ) : (
              <div className="muted">
                A newer release is published on your 4080 server and ready for 1-click install.
              </div>
            )}

            {!updateStatus.supported && (
              <div className="flag-box flag-warning">
                Running from a source checkout. Self-update is only enabled in the packaged{" "}
                <code>JeffAutomation.exe</code> app.
              </div>
            )}

            {extractionQueue.length > 0 && (
              <div className="flag-box flag-warning">
                Wait for active document extraction(s) to finish before installing this update.
              </div>
            )}

            {extractionQueue.length === 0 && cases.length > 0 && (
              <div className="flag-box flag-info">
                You have <strong>{cases.length}</strong> open case(s) in your queue. Your open
                cases, PDFs, Officer Profile, and portal mappings will be preserved across the
                restart.
              </div>
            )}

            {updateStatus.error && (
              <div className="flag-box flag-error">{updateStatus.error}</div>
            )}

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button
                type="button"
                disabled={isUpdating}
                onClick={() => setShowUpdateModal(false)}
              >
                Later
              </button>
              <button
                type="button"
                className="primary"
                disabled={isUpdating || !updateStatus.supported || extractionQueue.length > 0}
                onClick={() => {
                  setShowUpdateModal(false);
                  void handleApplyUpdate();
                }}
              >
                {isUpdating
                  ? `Updating ${updatePct}%...`
                  : `Download & Install v${updateStatus.latest_version}`}
              </button>
            </div>
          </div>
        </div>
      )}

      {pendingConfirm && (
        <div
          className="modal-backdrop"
          onClick={() => {
            if (!confirmBusy) setPendingConfirm(null);
          }}
        >
          <div
            className="modal confirm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-modal-title"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 id="confirm-modal-title" style={{ margin: 0 }}>
              {pendingConfirm.kind === "wipe_case" ? "Wipe Case?" : "End Shift & Purge?"}
            </h3>
            <div style={{ fontSize: 12, lineHeight: 1.45 }}>
              {pendingConfirm.kind === "wipe_case" ? (
                <>
                  Delete local files and remove <strong>{pendingConfirm.label}</strong> from the
                  shift queue?
                </>
              ) : (
                <>
                  End shift and permanently wipe <strong>ALL</strong> temporary local PDFs,
                  crops, and case data on this PC?
                </>
              )}
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button
                type="button"
                disabled={confirmBusy}
                onClick={() => setPendingConfirm(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="danger-solid"
                disabled={confirmBusy}
                onClick={() => void handleConfirmAction()}
              >
                {confirmBusy
                  ? "Working..."
                  : pendingConfirm.kind === "wipe_case"
                    ? "Wipe Case"
                    : "End Shift & Purge"}
              </button>
            </div>
          </div>
        </div>
      )}

      {showSettings && (
        <OfficerProfileModal
          profile={profile}
          hubConfig={hubConfig}
          isSidePanel={mode === "sidepanel"}
          onOpenPortalMapping={() => setForceMappingMode(true)}
          onSaveProfile={async (next) => {
            const saved = await saveOfficerProfile(next);
            setProfile(saved);
          }}
          onSaveHubConfig={async (next) => {
            const saved = await saveHubConfig(next);
            setHubConfig({ ...EMPTY_HUB_CONFIG, ...saved });
          }}
          onClose={() => {
            setShowSettings(false);
          }}
        />
      )}
    </div>
  );
};
