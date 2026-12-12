import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  assignReceipt,
  closeDesktopWindow,
  connectHubWebSocket,
  detectUiMode,
  fetchHubState,
  fetchWindowState,
  minimizeDesktopWindow,
  patchCase,
  purgeSession,
  saveHubConfig,
  saveOfficerProfile,
  selectCase,
  startDesktopWindowDrag,
  startDesktopWindowResize,
  toggleMaximizeDesktopWindow,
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
  UiTheme,
  UnassignedReceipt
} from "./types";

// Centralized app title so renaming later is a one-line change (#31)
const APP_TITLE = "JeffAutomation";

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
  },
  ui_theme: "light"
};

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
  const [previewTheme, setPreviewTheme] = useState<UiTheme | null>(null);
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
  const [forceMappingMode, setForceMappingMode] = useState(false);
  const [detectedPage, setDetectedPage] = useState<string>("");
  const [errorBanner, setErrorBanner] = useState<string>("");
  const [windowMaximized, setWindowMaximized] = useState(false);

  const activeTheme: UiTheme = previewTheme ?? hubConfig.ui_theme ?? "light";

  useEffect(() => {
    document.documentElement.dataset.theme = activeTheme;
  }, [activeTheme]);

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
    setGpuStatus(snap.gpu_status ?? "offline");
    if (snap.officer_profile) setProfile(snap.officer_profile);
    if (snap.hub_config) setHubConfig({ ...EMPTY_HUB_CONFIG, ...snap.hub_config });
    if (snap.portal_mappings) setPortalMappings(snap.portal_mappings);
  };

  useEffect(() => {
    void fetchHubState()
      .then(applySnapshot)
      .catch(() => setErrorBanner("Waiting for JeffAutomation Local Hub (127.0.0.1:47821)..."));

    if (mode === "desktop") {
      void fetchWindowState()
        .then((st) => setWindowMaximized(Boolean(st.maximized)))
        .catch(() => {});
    }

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
        } else if (event.type === "hub_config_updated" && p.hub_config) {
          setHubConfig({ ...EMPTY_HUB_CONFIG, ...(p.hub_config as HubConfig) });
          setPreviewTheme(null);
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
  }, [mode]);

  const activeIndex = cases.findIndex((c) => c.case_id === activeCaseId);
  const activeCase = activeIndex >= 0 ? cases[activeIndex] : (cases[0] ?? null);
  const stageACases = useMemo(() => cases.filter((c) => c.stage === "stage_a"), [cases]);

  const handleQuickThemeChange = async (nextTheme: UiTheme) => {
    const nextCfg: HubConfig = { ...hubConfig, ui_theme: nextTheme };
    setHubConfig(nextCfg);
    setPreviewTheme(null);
    try {
      const saved = await saveHubConfig(nextCfg);
      setHubConfig({ ...EMPTY_HUB_CONFIG, ...saved });
    } catch {
      // Keep optimistic theme applied locally
    }
  };

  const handleToggleMaximize = async () => {
    try {
      const res = await toggleMaximizeDesktopWindow();
      setWindowMaximized(Boolean(res.maximized));
    } catch {
      // Ignore outside native desktop host
    }
  };

  const handleUploadSingle = async (files: File[]) => {
    setBusy(true);
    setErrorBanner("");
    setExtractionProgress({
      active: true,
      step: `Uploading ${files.length} PDF(s) to Local Hub & extraction server...`,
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
      step: `Batch extracting ${files.length} PDF(s) on server...`,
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
      ? (documentId: string, pageIndex: number, label: string) => {
          setFocusTarget({
            documentId,
            pageIndex: Math.max(0, pageIndex || 0),
            label,
            nonce: Date.now()
          });
        }
      : undefined;

  const serverPillClass =
    gpuStatus === "ready"
      ? "pill-ready"
      : gpuStatus === "waking"
        ? "pill-waking"
        : "pill-disconnected";
  const serverPillLabel =
    gpuStatus === "ready"
      ? "Server Connected"
      : gpuStatus === "waking"
        ? "Waking Server..."
        : "Server Disconnected";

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
              onClick={() => void selectCase(c.case_id)}
              onDragOver={mode === "desktop" ? (e) => e.preventDefault() : undefined}
              onDrop={
                mode === "desktop"
                  ? (e) => {
                      const rid = e.dataTransfer.getData("text/receipt-id");
                      if (rid && c.stage === "stage_a") {
                        e.preventDefault();
                        void assignReceipt(c.case_id, rid);
                      }
                    }
                  : undefined
              }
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
        {mode === "desktop" && (
          <button
            type="button"
            className="danger"
            onClick={() => void wipeCase(activeCase.case_id)}
          >
            Wipe Case
          </button>
        )}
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
        {mode === "desktop"
          ? "Drop a TR-13A packet (or TR-13B form) above — both the Desktop App and Chrome/Edge Side Panel stay synced instantaneously over localhost."
          : "Scan or drop packets in the JeffAutomation Desktop App — reviewed cases appear here ready to flip through and fill."}
      </div>
    </div>
  );

  return (
    <div className="app-shell">
      {mode === "desktop" && !windowMaximized && (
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
          className={`topbar-drag-area ${mode === "desktop" ? "pywebview-drag-region" : ""}`}
          onMouseDown={(e) => {
            if (mode === "desktop" && e.button === 0 && e.detail === 1) {
              void startDesktopWindowDrag();
            }
          }}
          onDoubleClick={() => {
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
          <span className={`pill ${serverPillClass}`}>
            <span className="dot" />
            {serverPillLabel}
          </span>
          {mode === "desktop" && (
            <span className={`pill ${wsConnected ? "pill-ready" : "pill-waking"}`}>
              {wsConnected ? "Hub Synced" : "Reconnecting..."}
            </span>
          )}
          <select
            className="theme-select"
            aria-label="Theme"
            title="Switch app theme"
            value={activeTheme}
            onChange={(e) => void handleQuickThemeChange(e.target.value as UiTheme)}
          >
            <option value="light">Light</option>
            <option value="dark">Dark</option>
            <option value="vscode-blue">Chill Blue</option>
          </select>
          <button type="button" onClick={() => setShowSettings(true)}>
            {mode === "desktop" ? "Officer Profile" : "Settings"}
          </button>
          {mode === "desktop" && (
            <button type="button" className="danger" onClick={() => void handleEndShift()}>
              End Shift &amp; Purge
            </button>
          )}

          {mode === "desktop" && (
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

      {showExtractionBanner && (
        <div className="extraction-banner" role="status" aria-live="polite">
          <div className="extraction-banner-row">
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className="spinner" />
              <span>
                {gpuStatus === "waking"
                  ? "Waking extraction server via Wake-on-LAN..."
                  : extractionProgress.step || "Extracting documents on server..."}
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
            forceMappingMode={forceMappingMode}
            onMappingModeChange={setForceMappingMode}
            onDetectedPageChange={setDetectedPage}
            onMappingsUpdated={setPortalMappings}
          />
          {queueList}
          <div className="card">{reviewPanel}</div>
        </main>
      )}

      {showSettings && (
        <OfficerProfileModal
          profile={profile}
          hubConfig={hubConfig}
          isSidePanel={mode === "sidepanel"}
          onPreviewTheme={setPreviewTheme}
          onOpenPortalMapping={() => setForceMappingMode(true)}
          onSaveProfile={async (next) => {
            const saved = await saveOfficerProfile(next);
            setProfile(saved);
          }}
          onSaveHubConfig={async (next) => {
            const saved = await saveHubConfig(next);
            setHubConfig({ ...EMPTY_HUB_CONFIG, ...saved });
            setPreviewTheme(null);
          }}
          onClose={() => {
            setPreviewTheme(null);
            setShowSettings(false);
          }}
        />
      )}
    </div>
  );
};
