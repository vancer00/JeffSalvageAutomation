import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  assignReceipt,
  connectHubWebSocket,
  detectUiMode,
  fetchHubState,
  patchCase,
  purgeSession,
  saveHubConfig,
  saveOfficerProfile,
  selectCase,
  uploadBulkBatch,
  uploadSingleCase,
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
  ReceiptReconciliation,
  UnassignedReceipt
} from "./types";

const EMPTY_PROFILE: OfficerProfile = {
  agency: "",
  rank: "",
  police_complaint_number: "",
  badge_number: "",
  svi_number: "",
  telephone_number: ""
};

const EMPTY_HUB_CONFIG: HubConfig = {
  worker_url: "http://192.168.1.100:47822",
  worker_auth_token: "",
  worker_mac_address: "",
  worker_broadcast_ip: "255.255.255.255",
  session_retention_hours: 24,
  date_formats: {
    records_inspection_date: "DD-MM-YYYY",
    physical_inspection_date: "DD-MM-YYYY",
    lein_ncic_check_date: "DD-MM-YYYY"
  }
};

export const App: React.FC = () => {
  const mode = useMemo(() => detectUiMode(), []);
  const [wsConnected, setWsConnected] = useState(false);
  const [cases, setCases] = useState<InspectionCase[]>([]);
  const [activeCaseId, setActiveCaseId] = useState<string | null>(null);
  const [unassignedReceipts, setUnassignedReceipts] = useState<UnassignedReceipt[]>([]);
  const [reconciliations, setReconciliations] = useState<Record<string, ReceiptReconciliation>>({});
  const [gpuStatus, setGpuStatus] = useState<GpuStatus>("ready");
  const [profile, setProfile] = useState<OfficerProfile>(EMPTY_PROFILE);
  const [hubConfig, setHubConfig] = useState<HubConfig>(EMPTY_HUB_CONFIG);
  const [portalMappings, setPortalMappings] = useState<PortalMappings>({ origin: "", pages: {} });
  const [busy, setBusy] = useState(false);
  const [extractionProgress, setExtractionProgress] = useState<ExtractionProgress>({
    active: false,
    step: "",
    progress: 0
  });
  const [completionToast, setCompletionToast] = useState<string>("");
  const toastTimerRef = useRef<number | null>(null);
  const [focusTarget, setFocusTarget] = useState<CropFocusTarget | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [detectedPage, setDetectedPage] = useState<string>("");
  const [errorBanner, setErrorBanner] = useState<string>("");

  const showToast = (msg: string) => {
    setCompletionToast(msg);
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setCompletionToast(""), 4500);
  };

  const applySnapshot = (snap: HubStateSnapshot) => {
    setCases(snap.cases ?? []);
    setActiveCaseId(snap.active_case_id ?? snap.cases?.[0]?.case_id ?? null);
    setUnassignedReceipts(snap.unassigned_receipts ?? []);
    if (snap.reconciliations) setReconciliations(snap.reconciliations);
    setGpuStatus(snap.gpu_status ?? "ready");
    if (snap.officer_profile) setProfile(snap.officer_profile);
    if (snap.hub_config) setHubConfig(snap.hub_config);
    if (snap.portal_mappings) setPortalMappings(snap.portal_mappings);
  };

  useEffect(() => {
    void fetchHubState()
      .then(applySnapshot)
      .catch(() => setErrorBanner("Waiting for JeffAutomation Local Hub (127.0.0.1:47821)..."));

    const disconnect = connectHubWebSocket(
      (event) => {
        setErrorBanner("");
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
        } else if (event.type === "case_extraction_progress") {
          const isActive = p.active !== false;
          const step = String(p.step || "Extracting document...");
          const progress = Number(p.progress ?? 0);
          setExtractionProgress({ active: isActive, step, progress });
          if (!isActive) {
            showToast("Extraction complete — case ready to review.");
          }
        } else if (event.type === "case_updated" && p.case) {
          const updated = p.case as InspectionCase;
          setCases((prev) => prev.map((c) => (c.case_id === updated.case_id ? updated : c)));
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
        } else if (event.type === "profile_updated" && p.officer_profile) {
          setProfile(p.officer_profile as OfficerProfile);
        } else if (event.type === "mappings_updated" && p.portal_mappings) {
          setPortalMappings(p.portal_mappings as PortalMappings);
        } else if (event.type === "session_purged") {
          setCases([]);
          setUnassignedReceipts([]);
          setReconciliations({});
          setActiveCaseId(null);
          setFocusTarget(null);
        }
      },
      (connected) => {
        setWsConnected(connected);
        if (connected) setErrorBanner("");
      }
    );

    return () => {
      disconnect();
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    };
  }, []);

  const activeIndex = cases.findIndex((c) => c.case_id === activeCaseId);
  const activeCase = activeIndex >= 0 ? cases[activeIndex] : (cases[0] ?? null);
  const stageACases = useMemo(() => cases.filter((c) => c.stage === "stage_a"), [cases]);

  const handleUploadSingle = async (files: File[]) => {
    setBusy(true);
    setErrorBanner("");
    setExtractionProgress({
      active: true,
      step: `Uploading ${files.length} PDF(s) to Local Hub & 4080 worker...`,
      progress: 0.08
    });
    try {
      await uploadSingleCase(files);
      showToast(`Extracted ${files.length} file(s) — ready to review.`);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setBusy(false);
      setExtractionProgress({ active: false, step: "", progress: 0 });
    }
  };

  const handleUploadBulk = async (files: File[]) => {
    setBusy(true);
    setErrorBanner("");
    setExtractionProgress({
      active: true,
      step: `Batch extracting ${files.length} PDF(s) on 4080 worker...`,
      progress: 0.08
    });
    try {
      const res = await uploadBulkBatch(files);
      showToast(
        `Batch complete: ${res.cases.length} vehicle case(s), ${res.unassigned_receipts.length} unassigned receipt(s).`
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Bulk upload failed");
    } finally {
      setBusy(false);
      setExtractionProgress({ active: false, step: "", progress: 0 });
    }
  };

  const handlePatchStage = async (key: "stage_a" | "stage_b", patch: Record<string, unknown>) => {
    if (!activeCase) return;
    setCases((prev) =>
      prev.map((c) =>
        c.case_id === activeCase.case_id
          ? {
              ...c,
              [key]: { ...((c[key] as unknown as Record<string, unknown>) ?? {}), ...patch }
            }
          : c
      )
    );
    try {
      await patchCase(activeCase.case_id, { [key]: patch });
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to save edit");
    }
  };

  const handleStepCase = (delta: number) => {
    if (!cases.length) return;
    const nextIdx = Math.max(
      0,
      Math.min(cases.length - 1, (activeIndex >= 0 ? activeIndex : 0) + delta)
    );
    const next = cases[nextIdx];
    if (next) void selectCase(next.case_id);
  };

  const handleEndShift = async () => {
    if (!window.confirm("End Shift & Purge ALL temporary local PDFs and case data on this PC?")) {
      return;
    }
    await purgeSession();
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
      ? (documentId: string, label: string) => {
          setFocusTarget({
            documentId,
            pageIndex: 0,
            label,
            nonce: Date.now()
          });
        }
      : undefined;

  const gpuPillClass =
    gpuStatus === "ready"
      ? "pill-ready"
      : gpuStatus === "waking"
        ? "pill-waking"
        : "pill-manual";
  const gpuPillLabel =
    gpuStatus === "ready"
      ? "4080 Ready"
      : gpuStatus === "waking"
        ? "Waking 4080..."
        : "Manual Mode";

  const showExtractionBanner = busy || extractionProgress.active;
  const pct = Math.max(8, Math.min(100, Math.round((extractionProgress.progress || 0.1) * 100)));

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
        <div className="muted">Queue is empty. Drop PDFs above to start your shift.</div>
      ) : (
        cases.map((c) => {
          const isActive = activeCase?.case_id === c.case_id;
          const unresolvedCount = c.flags.filter((f) => !f.resolved).length;
          return (
            <div
              key={c.case_id}
              className={`queue-item ${isActive ? "active" : ""}`}
              onClick={() => void selectCase(c.case_id)}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                const rid = e.dataTransfer.getData("text/receipt-id");
                if (rid && c.stage === "stage_a") {
                  e.preventDefault();
                  void assignReceipt(c.case_id, rid);
                }
              }}
            >
              <div className="queue-item-header">
                <span className={`pill ${c.stage === "stage_a" ? "pill-stage-a" : "pill-stage-b"}`}>
                  {c.stage === "stage_a" ? "TR-13A" : "TR-13B"}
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

  const reviewPanel = activeCase ? (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
        <div>
          <span
            className={`pill ${activeCase.stage === "stage_a" ? "pill-stage-a" : "pill-stage-b"}`}
          >
            {activeCase.stage === "stage_a" ? "Stage A (TR-13A)" : "Stage B (TR-13B)"}
          </span>{" "}
          <strong>{activeCase.display_label}</strong>
        </div>
        <button
          type="button"
          className="danger"
          onClick={() => void wipeCase(activeCase.case_id)}
        >
          Wipe Case
        </button>
      </div>

      {activeCase.stage === "stage_a" && activeCase.stage_a && (
        <StageAReview
          caseData={activeCase}
          profile={profile}
          reconciliation={reconciliations[activeCase.case_id] ?? null}
          activePortalPage={detectedPage}
          onPatchStageA={(patch) => void handlePatchStage("stage_a", patch)}
          onFocusCrop={handleFocusCrop}
          onJumpToDocument={handleJumpToDocument}
        />
      )}

      {activeCase.stage === "stage_b" && activeCase.stage_b && (
        <StageBReview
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
        Drop a TR-13A packet (or TR-13B form) into either the Desktop Companion App or Chrome/Edge
        Side Panel—both stay synced instantaneously over localhost.
      </div>
    </div>
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand">
          <span>JeffAutomation</span>
          {cases.length > 0 && (
            <span className="muted" style={{ color: "#cbd5e1" }}>
              Case {Math.max(1, activeIndex + 1)} of {cases.length}
            </span>
          )}
        </div>
        <div className="topbar-controls">
          <span className={`pill ${gpuPillClass}`}>
            <span className="dot" />
            {gpuPillLabel}
          </span>
          <span className={`pill ${wsConnected ? "pill-ready" : "pill-waking"}`}>
            {wsConnected ? "Hub Synced" : "Reconnecting..."}
          </span>
          <button type="button" onClick={() => setShowSettings(true)}>
            Officer Profile
          </button>
          <button type="button" className="danger" onClick={() => void handleEndShift()}>
            End Shift &amp; Purge
          </button>
        </div>
      </header>

      {showExtractionBanner && (
        <div className="extraction-banner" role="status" aria-live="polite">
          <div className="extraction-banner-row">
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="spinner" />
              <span>
                {gpuStatus === "waking"
                  ? "Waking LAN 4080 PC via Wake-on-LAN..."
                  : extractionProgress.step || "Extracting documents on RTX 4080..."}
              </span>
            </div>
            <span>{pct}%</span>
          </div>
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${pct}%` }} />
          </div>
        </div>
      )}

      {!showExtractionBanner && completionToast && (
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

      {errorBanner && (
        <div className="flag-box flag-error" style={{ borderRadius: 0 }}>
          {errorBanner}
        </div>
      )}

      {mode === "desktop" ? (
        <main className="workspace-desktop">
          <section className="pane">
            <DropZones
              busy={showExtractionBanner}
              onUploadSingleCase={(files) => void handleUploadSingle(files)}
              onUploadBulkBatch={(files) => void handleUploadBulk(files)}
              unassignedReceipts={unassignedReceipts}
              stageACases={stageACases}
              onAssignReceipt={(cid, rid) => void assignReceipt(cid, rid)}
            />
            {queueList}
          </section>

          <section className="pane">
            <PdfViewer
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
            portalMappings={portalMappings}
            onDetectedPageChange={setDetectedPage}
            onMappingsUpdated={setPortalMappings}
          />
          <DropZones
            busy={showExtractionBanner}
            onUploadSingleCase={(files) => void handleUploadSingle(files)}
            onUploadBulkBatch={(files) => void handleUploadBulk(files)}
            unassignedReceipts={unassignedReceipts}
            stageACases={stageACases}
            onAssignReceipt={(cid, rid) => void assignReceipt(cid, rid)}
          />
          {queueList}
          <div className="card">{reviewPanel}</div>
        </main>
      )}

      {showSettings && (
        <OfficerProfileModal
          profile={profile}
          hubConfig={hubConfig}
          onSaveProfile={async (next) => {
            const saved = await saveOfficerProfile(next);
            setProfile(saved);
          }}
          onSaveHubConfig={async (next) => {
            const saved = await saveHubConfig(next);
            setHubConfig(saved);
          }}
          onClose={() => setShowSettings(false)}
        />
      )}
    </div>
  );
};
