import React, { useEffect, useState } from "react";
import { fetchPortalPayload, savePortalMappings } from "../api";
import type { DateFormat, FieldMappingRecipe, InspectionCase, PortalMappings } from "../types";

interface SidePanelBridgeProps {
  activeCase: InspectionCase | null;
  portalMappings: PortalMappings;
  onDetectedPageChange: (pageId: string) => void;
  onMappingsUpdated: (mappings: PortalMappings) => void;
}

const STAGE_A_FIELDS: Record<string, string[]> = {
  A1: ["owner_name", "owner_phone", "ownership_type"],
  A2: ["officer_agency", "officer_rank", "police_complaint_number"],
  A3: ["street", "city", "state", "zip_code", "unit_type", "unit_number", "address_line_2"],
  A4: [
    "vin",
    "title_number",
    "title_state",
    "mechanic_number",
    "has_dln",
    "dln_state",
    "applicant_dln",
    "mi_dln"
  ]
};

const STAGE_B_FIELDS: Record<string, string[]> = {
  B1: ["control_number"],
  B2: [
    "records_inspection_duration_min",
    "records_inspection_date",
    "dealer_number",
    "physical_inspection_duration_min",
    "physical_inspection_date",
    "inspection_fee",
    "lein_ncic_check_date"
  ],
  B3: ["street", "city", "state", "zip_code", "unit_type", "unit_number", "address_line_2"],
  B4: [
    "applicant_first_name",
    "applicant_middle_name",
    "applicant_last_name",
    "has_dln",
    "dln_state",
    "dln_number"
  ],
  B5: [
    "has_public_vin_plate",
    "missing_vin_plate_reason",
    "public_vin",
    "engine_number",
    "unibody_secondary_vin",
    "frame_secondary_vin",
    "transmission_number",
    "federal_cert_label_vin"
  ],
  B6: [
    "requires_parts_labeling",
    "part_left_front_fender",
    "part_right_front_fender",
    "part_left_front_door",
    "part_right_front_door",
    "part_left_rear_door",
    "part_right_rear_door",
    "part_trunk_floor_pan",
    "part_left_rear_quarter",
    "part_right_rear_quarter",
    "part_front_bumper",
    "part_rear_bumper",
    "part_hood",
    "part_deck_lid_tailgate",
    "part_pickup_cargo_box",
    "comments"
  ],
  B7: ["officer_badge_number"]
};

const DATE_FIELDS = new Set([
  "records_inspection_date",
  "physical_inspection_date",
  "lein_ncic_check_date"
]);

const DATE_FORMATS: DateFormat[] = ["DD-MM-YYYY", "MM/DD/YYYY", "MM-DD-YYYY", "YYYY-MM-DD"];

declare global {
  interface Window {
    chrome?: {
      tabs?: {
        query: (q: { active: boolean; currentWindow: boolean }) => Promise<Array<{ id?: number; url?: string }>>;
        sendMessage: (tabId: number, message: unknown) => Promise<unknown>;
      };
      runtime?: {
        onMessage?: {
          addListener: (cb: (msg: Record<string, unknown>) => void) => void;
          removeListener: (cb: (msg: Record<string, unknown>) => void) => void;
        };
      };
    };
  }
}

async function sendToActiveTab(message: unknown): Promise<Record<string, unknown> | null> {
  if (!window.chrome?.tabs) return null;
  const tabs = await window.chrome.tabs.query({ active: true, currentWindow: true });
  const tabId = tabs[0]?.id;
  if (tabId === undefined) return null;
  try {
    const resp = await window.chrome.tabs.sendMessage(tabId, message);
    return (resp as Record<string, unknown>) ?? null;
  } catch {
    return null;
  }
}

export const SidePanelBridge: React.FC<SidePanelBridgeProps> = ({
  activeCase,
  portalMappings,
  onDetectedPageChange,
  onMappingsUpdated
}) => {
  const [detectedPage, setDetectedPage] = useState<string>("");
  const [autoFillOnLoad, setAutoFillOnLoad] = useState<boolean>(false);
  const [mappingMode, setMappingMode] = useState<boolean>(false);
  const [mapPageId, setMapPageId] = useState<string>("A1");
  const [pickingField, setPickingField] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string>("");

  const isExtensionEnv = Boolean(window.chrome?.tabs);

  useEffect(() => {
    if (!isExtensionEnv) return;

    const handleRuntimeMsg = async (msg: Record<string, unknown>) => {
      if (msg.type === "WIZARD_PAGE_DETECTED") {
        const pageId = String(msg.pageId || "");
        setDetectedPage(pageId);
        if (pageId) {
          onDetectedPageChange(pageId);
          if (autoFillOnLoad && activeCase) {
            await handleFillPage(pageId, true);
          }
        }
      } else if (msg.type === "FIELD_PICKED") {
        const field = String(msg.field || "");
        const recipe = msg.recipe as FieldMappingRecipe;
        const pageOrigin = String(msg.origin || portalMappings.origin || "");
        const existingPage = portalMappings.pages[mapPageId] ?? {
          pageId: mapPageId,
          anchorText: String(msg.headingHint || ""),
          fields: {}
        };
        const nextMappings: PortalMappings = {
          origin: pageOrigin,
          pages: {
            ...portalMappings.pages,
            [mapPageId]: {
              ...existingPage,
              fields: {
                ...existingPage.fields,
                [field]: {
                  ...recipe,
                  field,
                  ...(DATE_FIELDS.has(field) ? { dateFormat: "DD-MM-YYYY" as DateFormat } : {})
                }
              }
            }
          }
        };
        const saved = await savePortalMappings(nextMappings);
        onMappingsUpdated(saved);
        setPickingField(null);
        setStatusMsg(`Mapped ${mapPageId}.${field}`);
      } else if (msg.type === "ANCHOR_PICKED") {
        const anchorText = String(msg.anchorText || "");
        const existingPage = portalMappings.pages[mapPageId] ?? {
          pageId: mapPageId,
          fields: {}
        };
        const nextMappings: PortalMappings = {
          ...portalMappings,
          origin: String(msg.origin || portalMappings.origin || ""),
          pages: {
            ...portalMappings.pages,
            [mapPageId]: { ...existingPage, anchorText }
          }
        };
        const saved = await savePortalMappings(nextMappings);
        onMappingsUpdated(saved);
        setStatusMsg(`Saved page anchor for ${mapPageId}`);
      }
    };

    window.chrome?.runtime?.onMessage?.addListener(handleRuntimeMsg);
    // Sync mappings to content script for auto-detection
    void sendToActiveTab({ type: "SYNC_MAPPINGS", mappings: portalMappings }).then((res) => {
      if (res?.pageId) {
        setDetectedPage(String(res.pageId));
        onDetectedPageChange(String(res.pageId));
      }
    });

    return () => {
      window.chrome?.runtime?.onMessage?.removeListener(handleRuntimeMsg);
    };
  }, [isExtensionEnv, portalMappings, autoFillOnLoad, activeCase, mapPageId]);

  const handleFillPage = async (targetPageId?: string, isAuto = false) => {
    if (!activeCase) {
      setStatusMsg("Select a vehicle case first.");
      return;
    }
    const pageId = targetPageId || detectedPage || (activeCase.stage === "stage_a" ? "A1" : "B1");
    const pageMap = portalMappings.pages[pageId];
    if (!pageMap || Object.keys(pageMap.fields).length === 0) {
      setStatusMsg(`No fields mapped for ${pageId} yet — open Map Portal Fields.`);
      return;
    }

    const payload = await fetchPortalPayload(activeCase.case_id);
    const pageValues = payload.pages[pageId] ?? {};
    const unresolvedFlags = payload.flags.filter(
      (f) => !f.resolved && (f.severity === "error" || f.severity === "warning")
    );
    const mappedFieldNames = new Set(Object.keys(pageMap.fields));
    const pageHasFlags = unresolvedFlags.some((f) => mappedFieldNames.has(f.field));

    if (isAuto && pageHasFlags) {
      setStatusMsg(`Auto-fill paused on ${pageId}: review amber/red flags first.`);
      return;
    }

    const res = await sendToActiveTab({
      type: "FILL_WIZARD_PAGE",
      pageId,
      mapping: pageMap,
      values: pageValues
    });
    if (res?.ok) {
      setStatusMsg(`Filled ${res.filledCount ?? 0} field(s) on ${pageId}. Review & click Next yourself.`);
    } else {
      setStatusMsg(String(res?.error || "Open the State portal tab to fill fields."));
    }
  };

  const startPicking = async (field: string) => {
    setPickingField(field);
    setStatusMsg(`Click the "${field}" input on the webpage...`);
    await sendToActiveTab({ type: "START_FIELD_PICK", field });
  };

  const startPickingAnchor = async () => {
    setStatusMsg(`Click the unique heading/title on the webpage for ${mapPageId}...`);
    await sendToActiveTab({ type: "START_ANCHOR_PICK", pageId: mapPageId });
  };

  const updateDateFormat = async (field: string, fmt: DateFormat) => {
    const page = portalMappings.pages[mapPageId];
    if (!page?.fields[field]) return;
    const next: PortalMappings = {
      ...portalMappings,
      pages: {
        ...portalMappings.pages,
        [mapPageId]: {
          ...page,
          fields: {
            ...page.fields,
            [field]: { ...page.fields[field], dateFormat: fmt }
          }
        }
      }
    };
    const saved = await savePortalMappings(next);
    onMappingsUpdated(saved);
  };

  const exportMappingsJson = () => {
    const blob = new Blob([JSON.stringify(portalMappings, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "jeff-portal-mappings.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const allPages = { ...STAGE_A_FIELDS, ...STAGE_B_FIELDS };
  const currentFields = allPages[mapPageId] ?? [];
  const currentMapped = portalMappings.pages[mapPageId]?.fields ?? {};

  return (
    <div className="sidepanel-bar">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
        <div>
          <strong>State Portal Filler</strong>{" "}
          <span className="pill pill-stage-a">{detectedPage || "No page detected"}</span>
        </div>
        <button type="button" onClick={() => setMappingMode((m) => !m)}>
          {mappingMode ? "Done Mapping" : "Map Fields"}
        </button>
      </div>

      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        <button
          type="button"
          className="primary"
          disabled={!activeCase}
          onClick={() => void handleFillPage()}
        >
          Fill Page ({detectedPage || (activeCase?.stage === "stage_b" ? "B1" : "A1")})
        </button>
        <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11 }}>
          <input
            type="checkbox"
            style={{ width: "auto" }}
            checked={autoFillOnLoad}
            onChange={(e) => setAutoFillOnLoad(e.target.checked)}
          />
          Auto-fill on page load (never clicks Next/Submit)
        </label>
      </div>

      {statusMsg && <div className="muted" style={{ color: "var(--primary)" }}>{statusMsg}</div>}

      {mappingMode && (
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <select value={mapPageId} onChange={(e) => setMapPageId(e.target.value)}>
              {Object.keys(allPages).map((pid) => (
                <option key={pid} value={pid}>
                  {pid.startsWith("A") ? `Stage A — Page ${pid.slice(1)}` : `Stage B — Page ${pid.slice(1)}`}
                </option>
              ))}
            </select>
            <button type="button" onClick={() => void startPickingAnchor()}>
              Pick Page Anchor
            </button>
          </div>
          <div className="muted">
            Anchor: <code>{portalMappings.pages[mapPageId]?.anchorText || "(Not set)"}</code>
          </div>
          <div style={{ maxHeight: 200, overflowY: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
            {currentFields.map((field) => {
              const recipe = currentMapped[field];
              return (
                <div
                  key={field}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 4,
                    fontSize: 11,
                    borderBottom: "1px solid var(--border-light)",
                    paddingBottom: 3
                  }}
                >
                  <span>
                    <strong>{field}</strong>{" "}
                    <span className="muted">{recipe ? "✓ mapped" : "unmapped"}</span>
                  </span>
                  <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
                    {DATE_FIELDS.has(field) && recipe && (
                      <select
                        style={{ width: "auto", fontSize: 10, padding: "2px 4px" }}
                        value={recipe.dateFormat ?? "DD-MM-YYYY"}
                        onChange={(e) => void updateDateFormat(field, e.target.value as DateFormat)}
                      >
                        {DATE_FORMATS.map((f) => (
                          <option key={f} value={f}>
                            {f}
                          </option>
                        ))}
                      </select>
                    )}
                    <button
                      type="button"
                      className={pickingField === field ? "primary" : ""}
                      style={{ fontSize: 10, padding: "2px 6px" }}
                      onClick={() => void startPicking(field)}
                    >
                      {pickingField === field ? "Click site..." : "Pick"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
            <button type="button" onClick={exportMappingsJson}>
              Export JSON Backup
            </button>
            <label style={{ fontSize: 11, cursor: "pointer" }}>
              <span className="muted">Import JSON: </span>
              <input
                type="file"
                accept=".json"
                style={{ width: 130, fontSize: 10 }}
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  const parsed = JSON.parse(await file.text()) as PortalMappings;
                  const saved = await savePortalMappings(parsed);
                  onMappingsUpdated(saved);
                  setStatusMsg("Imported portal mappings backup.");
                }}
              />
            </label>
          </div>
        </div>
      )}
    </div>
  );
};
