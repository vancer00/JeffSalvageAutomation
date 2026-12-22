import React, { useCallback, useEffect, useRef, useState } from "react";
import { fetchPortalPayload, savePortalMappings } from "../api";
import type { DateFormat, FieldMappingRecipe, InspectionCase, PortalMappings } from "../types";

interface SidePanelBridgeProps {
  activeCase: InspectionCase | null;
  activeStage?: "stage_a" | "stage_b";
  onStageChange?: (stage: "stage_a" | "stage_b") => void;
  portalMappings: PortalMappings;
  forceMappingMode?: boolean;
  onMappingModeChange?: (open: boolean) => void;
  onDetectedPageChange: (pageId: string) => void;
  onMappingsUpdated: (mappings: PortalMappings) => void;
}

const STAGE_A_FIELDS: Record<string, string[]> = {
  A1: [
    "ownership_type",
    "owner_first_name",
    "owner_middle_name",
    "owner_last_name",
    "owner_name",
    "owner_phone"
  ],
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
        onUpdated?: {
          addListener: (cb: (tabId: number, changeInfo: { status?: string; url?: string }) => void) => void;
          removeListener: (cb: (tabId: number, changeInfo: { status?: string; url?: string }) => void) => void;
        };
        onActivated?: {
          addListener: (cb: (activeInfo: { tabId: number }) => void) => void;
          removeListener: (cb: (activeInfo: { tabId: number }) => void) => void;
        };
      };
      scripting?: {
        executeScript: <T = unknown>(opts: {
          target: { tabId: number; allFrames?: boolean };
          files?: string[];
          func?: (...args: unknown[]) => T | Promise<T>;
          args?: unknown[];
        }) => Promise<Array<{ frameId?: number; result?: T }>>;
      };
      permissions?: {
        request: (perms: { origins: string[] }) => Promise<boolean>;
      };
      runtime?: {
        getManifest?: () => { version?: string };
        reload?: () => void;
        onMessage?: {
          addListener: (cb: (msg: Record<string, unknown>) => boolean | void) => void;
          removeListener: (cb: (msg: Record<string, unknown>) => boolean | void) => void;
        };
      };
    };
  }
}

interface TabSendResult {
  ok: boolean;
  data: Record<string, unknown> | null;
  error?: string;
}

function isPageInOtherStage(pageId: string, activeStage: "stage_a" | "stage_b"): boolean {
  if (!pageId) return false;
  if (activeStage === "stage_a") return pageId.startsWith("B");
  return pageId.startsWith("A");
}

async function ensureAndSendAllFrames(
  message: Record<string, unknown>,
  allowRequestPerm = false
): Promise<TabSendResult> {
  if (!window.chrome?.tabs) {
    return { ok: false, data: null, error: "Chrome/Edge extension API unavailable." };
  }
  const tabs = await window.chrome.tabs.query({ active: true, currentWindow: true });
  const tab = tabs[0];
  if (tab?.id === undefined) {
    return { ok: false, data: null, error: "No active browser tab found." };
  }

  const runAcrossFrames = async (): Promise<TabSendResult | null> => {
    if (!window.chrome?.scripting) return null;
    try {
      const results = await window.chrome.scripting.executeScript<Record<string, unknown> | null>({
        target: { tabId: tab.id!, allFrames: true },
        func: (msg: unknown) => {
          const handler = (
            window as unknown as {
              __JEFF_AUTOMATION_HANDLE_MESSAGE__?: (m: unknown) => Promise<Record<string, unknown>>;
            }
          ).__JEFF_AUTOMATION_HANDLE_MESSAGE__;
          if (typeof handler !== "function") return null;
          return handler(msg);
        },
        args: [message]
      });
      const valid = results
        .map((r) => r?.result)
        .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === "object"));
      if (valid.length === 0) return null;

      if (message.type === "FILL_VISIBLE_FIELDS") {
        let totalFilled = 0;
        const filledPages = new Set<string>();
        let detectedPage = "";
        let lastError = "";
        for (const r of valid) {
          if (r.ok) {
            totalFilled += Number(r.filledCount ?? 0);
            for (const pid of (r.filledPages as string[] | undefined) ?? []) {
              if (pid) filledPages.add(pid);
            }
            if (!detectedPage && r.detectedPage) detectedPage = String(r.detectedPage);
          } else if (r.error) {
            lastError = String(r.error);
          }
        }
        return {
          ok: true,
          data: {
            ok: totalFilled > 0 || !lastError,
            filledCount: totalFilled,
            filledPages: Array.from(filledPages),
            detectedPage: detectedPage || Array.from(filledPages)[0] || "",
            ...(lastError && totalFilled === 0 ? { error: lastError } : {})
          }
        };
      }

      // For SYNC_MAPPINGS / PING: choose the frame with highest detection score
      let best: Record<string, unknown> = valid[0];
      let bestScore = Number(best.score ?? -1);
      for (const r of valid.slice(1)) {
        const sc = Number(r.score ?? -1);
        if (sc > bestScore || (sc === bestScore && r.pageId && !best.pageId)) {
          best = r;
          bestScore = sc;
        }
      }
      return { ok: true, data: best };
    } catch {
      return null;
    }
  };

  // First try fast path if content script is already loaded across frames
  const fastRes = await runAcrossFrames();
  if (fastRes) return fastRes;

  // Otherwise inject content.js dynamically across all frames (idempotent guard makes it safe)
  if (window.chrome.scripting) {
    try {
      await window.chrome.scripting.executeScript({
        target: { tabId: tab.id, allFrames: true },
        files: ["src/content.js"]
      });
    } catch {
      if (allowRequestPerm && tab.url && window.chrome.permissions) {
        try {
          const originPattern = `${new URL(tab.url).origin}/*`;
          const granted = await window.chrome.permissions.request({ origins: [originPattern] });
          if (granted) {
            await window.chrome.scripting.executeScript({
              target: { tabId: tab.id, allFrames: true },
              files: ["src/content.js"]
            });
          }
        } catch {
          // Fall through to actionable error message
        }
      }
    }

    const afterInject = await runAcrossFrames();
    if (afterInject) return afterInject;
  }

  // Fallback to chrome.tabs.sendMessage (e.g., if func execution blocked or mocked)
  try {
    const resp = (await window.chrome.tabs.sendMessage(tab.id, message)) as Record<string, unknown>;
    return { ok: true, data: resp ?? null };
  } catch (err) {
    return {
      ok: false,
      data: null,
      error: `Could not attach to this tab (${tab.url ? new URL(tab.url).hostname : "unknown"}). Click "Connect Tab" or refresh the State portal tab once. (${String(err)})`
    };
  }
}

async function ensureAndSendToActiveTab(
  message: Record<string, unknown>,
  allowRequestPerm = false
): Promise<TabSendResult> {
  if (
    message.type === "FILL_VISIBLE_FIELDS" ||
    message.type === "SYNC_MAPPINGS" ||
    message.type === "PING" ||
    message.type === "CANCEL_PICK"
  ) {
    return ensureAndSendAllFrames(message, allowRequestPerm);
  }
  if (!window.chrome?.tabs) {
    return { ok: false, data: null, error: "Chrome/Edge extension API unavailable." };
  }
  const tabs = await window.chrome.tabs.query({ active: true, currentWindow: true });
  const tab = tabs[0];
  if (tab?.id === undefined) {
    return { ok: false, data: null, error: "No active browser tab found." };
  }

  // Try sending directly to the already-injected content script
  try {
    const resp = (await window.chrome.tabs.sendMessage(tab.id, message)) as Record<string, unknown>;
    return { ok: true, data: resp ?? null };
  } catch {
    // Content script isn't loaded yet
  }

  if (window.chrome.scripting) {
    try {
      await window.chrome.scripting.executeScript({
        target: { tabId: tab.id, allFrames: true },
        files: ["src/content.js"]
      });
    } catch {
      if (allowRequestPerm && tab.url && window.chrome.permissions) {
        try {
          const originPattern = `${new URL(tab.url).origin}/*`;
          const granted = await window.chrome.permissions.request({ origins: [originPattern] });
          if (granted) {
            await window.chrome.scripting.executeScript({
              target: { tabId: tab.id, allFrames: true },
              files: ["src/content.js"]
            });
          }
        } catch {
          // Fall through
        }
      }
    }

    try {
      const resp = (await window.chrome.tabs.sendMessage(tab.id, message)) as Record<
        string,
        unknown
      >;
      return { ok: true, data: resp ?? null };
    } catch (err) {
      return {
        ok: false,
        data: null,
        error: `Could not attach to this tab (${tab.url ? new URL(tab.url).hostname : "unknown"}). Click "Connect Tab" or refresh the State portal tab once. (${String(err)})`
      };
    }
  }

  return {
    ok: false,
    data: null,
    error: "Portal script not connected. Refresh the State portal tab once and retry."
  };
}

export const SidePanelBridge: React.FC<SidePanelBridgeProps> = ({
  activeCase,
  activeStage,
  onStageChange,
  portalMappings,
  forceMappingMode = false,
  onMappingModeChange,
  onDetectedPageChange,
  onMappingsUpdated
}) => {
  const [tabConnected, setTabConnected] = useState<boolean>(false);
  const [detectedPage, setDetectedPage] = useState<string>("");
  const [autoFillOnLoad, setAutoFillOnLoad] = useState<boolean>(false);
  const [mappingMode, setMappingMode] = useState<boolean>(false);
  const [mapPageId, setMapPageId] = useState<string>("A1");
  const [pickingField, setPickingField] = useState<string | null>(null);
  const [pickingAnchor, setPickingAnchor] = useState<boolean>(false);
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [statusIsError, setStatusIsError] = useState<boolean>(false);
  const [needsMappingPrompt, setNeedsMappingPrompt] = useState<boolean>(false);

  const isExtensionEnv = Boolean(window.chrome?.tabs);

  useEffect(() => {
    if (forceMappingMode) {
      setMappingMode(true);
    }
  }, [forceMappingMode]);

  const setMappingOpen = (open: boolean) => {
    setMappingMode(open);
    onMappingModeChange?.(open);
  };

  const handleFillPage = useCallback(
    async (targetPageId?: string, isAuto = false) => {
      setNeedsMappingPrompt(false);
      if (!activeCase) {
        setStatusIsError(false);
        setStatusMsg("Select a vehicle case first.");
        return;
      }

      const hasStageA = Boolean(activeCase.stage_a);
      const hasStageB = Boolean(activeCase.stage_b);
      const hasBothStages = hasStageA && hasStageB;
      const checkPage = targetPageId || detectedPage;

      // For dual-stage A+B cases, infer stage from the open portal page; for single-stage, guard mismatch
      let targetStage: "stage_a" | "stage_b" = activeStage ?? activeCase.stage;
      if (hasBothStages) {
        if (checkPage.startsWith("A")) targetStage = "stage_a";
        else if (checkPage.startsWith("B")) targetStage = "stage_b";
        onStageChange?.(targetStage);
      } else {
        targetStage = hasStageA ? "stage_a" : "stage_b";
        if (isPageInOtherStage(checkPage, targetStage)) {
          const expected = targetStage === "stage_a" ? "Stage A (TR-13A)" : "Stage B (TR-13B)";
          const actual = checkPage.startsWith("A") ? "Stage A" : "Stage B";
          setStatusIsError(true);
          setStatusMsg(
            `Stage mismatch: portal shows ${actual} (${checkPage}), but the active case is ${expected}. Switch cases or navigate to the matching page.`
          );
          return;
        }
      }

      const stagePageIds =
        targetStage === "stage_a"
          ? ["A1", "A2", "A3", "A4"]
          : ["B1", "B2", "B3", "B4", "B5", "B6", "B7"];

      const stageMappings: PortalMappings["pages"] = {};
      for (const pid of stagePageIds) {
        const pm = portalMappings.pages[pid];
        if (pm && Object.keys(pm.fields).length > 0) {
          stageMappings[pid] = pm;
        }
      }

      if (Object.keys(stageMappings).length === 0) {
        setNeedsMappingPrompt(true);
        setStatusIsError(true);
        setStatusMsg(`No fields mapped for ${targetStage === "stage_a" ? "Stage A" : "Stage B"} yet — open Map Fields.`);
        return;
      }

      let payload;
      try {
        payload = await fetchPortalPayload(activeCase.case_id, targetStage);
      } catch (err) {
        setStatusIsError(true);
        setStatusMsg(err instanceof Error ? err.message : "Failed to load portal payload.");
        return;
      }
      const unresolvedFlags = payload.flags.filter(
        (f) => !f.resolved && (f.severity === "error" || f.severity === "warning")
      );

      if (isAuto) {
        const checkPageId = targetPageId || detectedPage;
        const checkMap = checkPageId ? stageMappings[checkPageId] : undefined;
        if (checkMap) {
          const mappedFieldNames = new Set(Object.keys(checkMap.fields));
          if (unresolvedFlags.some((f) => mappedFieldNames.has(f.field))) {
            setStatusIsError(true);
            setStatusMsg(`Auto-fill paused on ${checkPageId}: review amber/red flags first.`);
            return;
          }
        }
      }

      const res = await ensureAndSendToActiveTab(
        {
          type: "FILL_VISIBLE_FIELDS",
          stage: targetStage,
          stageMappings,
          stageValues: payload.pages,
          dateFormats: payload.date_formats ?? {}
        },
        !isAuto
      );
      if (res.ok && res.data?.ok) {
        setTabConnected(true);
        const filledCount = Number(res.data.filledCount ?? 0);
        const matchedPage = String(res.data.detectedPage || "");
        if (matchedPage) {
          setDetectedPage(matchedPage);
          onDetectedPageChange(matchedPage);
        }
        if (filledCount === 0) {
          setNeedsMappingPrompt(true);
          setStatusIsError(true);
          setStatusMsg(
            "No mapped fields visible on this screen — check Map Fields for this portal page."
          );
        } else {
          setNeedsMappingPrompt(false);
          setStatusIsError(false);
          const pageLabel = matchedPage ? ` on ${matchedPage}` : "";
          setStatusMsg(`Filled ${filledCount} field(s)${pageLabel}. Review & click Next yourself.`);
        }
      } else {
        setTabConnected(false);
        setStatusIsError(true);
        setStatusMsg(String(res.data?.error || res.error || "Open the State portal tab to fill."));
      }
    },
    [activeCase, activeStage, detectedPage, onDetectedPageChange, onStageChange, portalMappings]
  );

  const connectPortalTab = async () => {
    const ping = await ensureAndSendToActiveTab(
      { type: "SYNC_MAPPINGS", mappings: portalMappings },
      true
    );
    if (ping.ok) {
      setTabConnected(true);
      setStatusIsError(false);
      if (ping.data?.pageId) {
        setDetectedPage(String(ping.data.pageId));
        onDetectedPageChange(String(ping.data.pageId));
      }
      setStatusMsg("Connected to State portal tab!");
    } else {
      setTabConnected(false);
      setStatusIsError(true);
      setStatusMsg(ping.error || "Could not connect to active tab.");
    }
  };

  // Keep mutable values in refs so Chrome event listeners register once and never churn (#57)
  const portalMappingsRef = useRef(portalMappings);
  const autoFillOnLoadRef = useRef(autoFillOnLoad);
  const activeCaseRef = useRef(activeCase);
  const mapPageIdRef = useRef(mapPageId);
  const handleFillPageRef = useRef(handleFillPage);
  const onDetectedPageChangeRef = useRef(onDetectedPageChange);
  const onStageChangeRef = useRef(onStageChange);
  const onMappingsUpdatedRef = useRef(onMappingsUpdated);

  useEffect(() => {
    portalMappingsRef.current = portalMappings;
  }, [portalMappings]);
  useEffect(() => {
    autoFillOnLoadRef.current = autoFillOnLoad;
  }, [autoFillOnLoad]);
  useEffect(() => {
    activeCaseRef.current = activeCase;
  }, [activeCase]);
  useEffect(() => {
    mapPageIdRef.current = mapPageId;
  }, [mapPageId]);
  useEffect(() => {
    handleFillPageRef.current = handleFillPage;
  }, [handleFillPage]);
  useEffect(() => {
    onDetectedPageChangeRef.current = onDetectedPageChange;
  }, [onDetectedPageChange]);
  useEffect(() => {
    onStageChangeRef.current = onStageChange;
  }, [onStageChange]);
  useEffect(() => {
    onMappingsUpdatedRef.current = onMappingsUpdated;
  }, [onMappingsUpdated]);

  useEffect(() => {
    if (!isExtensionEnv) return;

    // Synchronous listener wrapper so MV3 message channel never breaks on a returned Promise
    const onMessage = (msg: Record<string, unknown>): boolean => {
      void (async () => {
        if (msg.type === "WIZARD_PAGE_DETECTED") {
          setTabConnected(true);
          const pageId = String(msg.pageId || "");
          setDetectedPage(pageId);
          onDetectedPageChangeRef.current(pageId);
          const curCase = activeCaseRef.current;
          if (curCase?.stage_a && curCase?.stage_b) {
            if (pageId.startsWith("A")) onStageChangeRef.current?.("stage_a");
            else if (pageId.startsWith("B")) onStageChangeRef.current?.("stage_b");
          }
          if (pageId && autoFillOnLoadRef.current && curCase) {
            await handleFillPageRef.current(pageId, true);
          }
        } else if (msg.type === "PICK_CANCELLED") {
          setPickingField(null);
          setPickingAnchor(false);
          const isBlocked = msg.reason === "blocked_button";
          setStatusIsError(isBlocked);
          setStatusMsg(
            isBlocked
              ? "Blocked: cannot map a Submit/Next/Navigation button for safety."
              : "Picker cancelled."
          );
        } else if (msg.type === "FIELD_PICKED") {
          const targetPageId = String(msg.pageId || mapPageIdRef.current);
          const field = String(msg.field || "");
          const recipe = msg.recipe as FieldMappingRecipe;
          const curMappings = portalMappingsRef.current;
          const pageOrigin = String(msg.origin || curMappings.origin || "");
          const existingPage = curMappings.pages[targetPageId] ?? {
            pageId: targetPageId,
            anchorText: String(msg.headingHint || ""),
            fields: {}
          };
          const nextMappings: PortalMappings = {
            origin: pageOrigin,
            pages: {
              ...curMappings.pages,
              [targetPageId]: {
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
          onMappingsUpdatedRef.current(saved);
          setPickingField(null);
          void ensureAndSendToActiveTab({ type: "CANCEL_PICK" }, false);
          setStatusIsError(false);
          setStatusMsg(`Saved mapping: ${targetPageId}.${field}`);
        } else if (msg.type === "ANCHOR_PICKED") {
          const targetPageId = String(msg.pageId || mapPageIdRef.current);
          const anchorText = String(msg.anchorText || "");
          const curMappings = portalMappingsRef.current;
          const existingPage = curMappings.pages[targetPageId] ?? {
            pageId: targetPageId,
            fields: {}
          };
          const nextMappings: PortalMappings = {
            ...curMappings,
            origin: String(msg.origin || curMappings.origin || ""),
            pages: {
              ...curMappings.pages,
              [targetPageId]: { ...existingPage, anchorText }
            }
          };
          const saved = await savePortalMappings(nextMappings);
          onMappingsUpdatedRef.current(saved);
          setPickingAnchor(false);
          void ensureAndSendToActiveTab({ type: "CANCEL_PICK" }, false);
          setStatusIsError(false);
          setStatusMsg(`Saved page anchor for ${targetPageId}: "${anchorText.slice(0, 40)}"`);
        }
      })();
      return false;
    };

    window.chrome?.runtime?.onMessage?.addListener(onMessage);

    const syncTab = () => {
      void ensureAndSendToActiveTab(
        { type: "SYNC_MAPPINGS", mappings: portalMappingsRef.current },
        false
      ).then((res) => {
        setTabConnected(res.ok);
        if (res.ok) {
          const pid = String(res.data?.pageId || "");
          setDetectedPage(pid);
          onDetectedPageChangeRef.current(pid);
        }
      });
    };

    syncTab();

    const onTabUpdated = (tabId: number, info: { status?: string; url?: string }) => {
      if (info.status !== "complete" && !info.url) return;
      void window.chrome?.tabs?.query({ active: true, currentWindow: true }).then((tabs) => {
        if (tabs[0]?.id === tabId) syncTab();
      });
    };
    const onTabActivated = () => syncTab();

    window.chrome?.tabs?.onUpdated?.addListener(onTabUpdated);
    window.chrome?.tabs?.onActivated?.addListener(onTabActivated);

    return () => {
      window.chrome?.runtime?.onMessage?.removeListener(onMessage);
      window.chrome?.tabs?.onUpdated?.removeListener(onTabUpdated);
      window.chrome?.tabs?.onActivated?.removeListener(onTabActivated);
    };
  }, [isExtensionEnv]);

  const startPicking = async (field: string) => {
    const res = await ensureAndSendToActiveTab(
      { type: "START_FIELD_PICK", field, pageId: mapPageId },
      true
    );
    if (!res.ok) {
      setTabConnected(false);
      setPickingField(null);
      setStatusIsError(true);
      setStatusMsg(res.error || "Could not start field picker on this tab.");
      return;
    }
    setTabConnected(true);
    setPickingAnchor(false);
    setPickingField(field);
    setStatusIsError(false);
    setStatusMsg(`Hover & click the "${field}" input on the portal (blue outline shows)...`);
  };

  const startPickingAnchor = async () => {
    const res = await ensureAndSendToActiveTab(
      { type: "START_ANCHOR_PICK", pageId: mapPageId },
      true
    );
    if (!res.ok) {
      setTabConnected(false);
      setPickingAnchor(false);
      setStatusIsError(true);
      setStatusMsg(res.error || "Could not start anchor picker on this tab.");
      return;
    }
    setTabConnected(true);
    setPickingField(null);
    setPickingAnchor(true);
    setStatusIsError(false);
    setStatusMsg(`Hover & click the unique heading for ${mapPageId} on the portal...`);
  };

  const cancelPicking = async () => {
    setPickingField(null);
    setPickingAnchor(false);
    await ensureAndSendToActiveTab({ type: "CANCEL_PICK" }, false);
    setStatusIsError(false);
    setStatusMsg("Picker cancelled.");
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
  const hasAnyMappedFields = Object.values(portalMappings.pages ?? {}).some(
    (p) => Object.keys(p?.fields ?? {}).length > 0
  );
  // Once connected & mapped, hide setup/mapping chrome so only Fill Page + Auto-fill appear (#34)
  const isStreamlinedReady = tabConnected && hasAnyMappedFields && !mappingMode;

  return (
    <div className="sidepanel-bar">
      {!isStreamlinedReady && (
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 6,
            flexWrap: "wrap"
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}>
            <strong>State Portal Filler</strong>
            <span className={`pill ${tabConnected ? "pill-ready" : "pill-waking"}`}>
              {tabConnected ? "Tab Connected" : "Not Connected"}
            </span>
            {detectedPage && <span className="pill pill-stage-a">{detectedPage}</span>}
          </div>
          <div style={{ display: "flex", gap: 4 }}>
            {!tabConnected && (
              <button type="button" onClick={() => void connectPortalTab()}>
                Connect Tab
              </button>
            )}
            <button type="button" onClick={() => setMappingOpen(!mappingMode)}>
              {mappingMode ? "Done Mapping" : "Map Fields"}
            </button>
          </div>
        </div>
      )}

      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        <button
          type="button"
          className="primary"
          disabled={!activeCase}
          onClick={() => void handleFillPage()}
        >
          {detectedPage ? `Fill Page (${detectedPage})` : "Fill Visible Fields"}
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

      {statusMsg && (
        <div
          className={statusIsError ? "flag-box flag-error" : "muted"}
          style={statusIsError ? undefined : { color: "var(--primary)", fontWeight: 600 }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
            <span>{statusMsg}</span>
            {statusIsError && isStreamlinedReady && needsMappingPrompt && (
              <button
                type="button"
                style={{ fontSize: 10, padding: "2px 6px" }}
                onClick={() => {
                  const fallbackStage = activeStage ?? activeCase?.stage ?? "stage_a";
                  const target = detectedPage || (fallbackStage === "stage_b" ? "B1" : "A1");
                  setMapPageId(target);
                  setMappingOpen(true);
                }}
              >
                Map {detectedPage || ((activeStage ?? activeCase?.stage) === "stage_b" ? "B1" : "A1")}
              </button>
            )}
          </div>
        </div>
      )}

      {mappingMode && (
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <select value={mapPageId} onChange={(e) => setMapPageId(e.target.value)}>
              {Object.keys(allPages).map((pid) => (
                <option key={pid} value={pid}>
                  {pid.startsWith("A")
                    ? `Stage A — Page ${pid.slice(1)}`
                    : `Stage B — Page ${pid.slice(1)}`}
                </option>
              ))}
            </select>
            <button
              type="button"
              className={pickingAnchor ? "primary" : ""}
              onClick={() => void startPickingAnchor()}
            >
              {pickingAnchor ? "Click heading..." : "Pick Page Anchor"}
            </button>
            {(pickingField || pickingAnchor) && (
              <button type="button" className="danger" onClick={() => void cancelPicking()}>
                Cancel
              </button>
            )}
          </div>
          <div className="muted">
            Anchor: <code>{portalMappings.pages[mapPageId]?.anchorText || "(Not set)"}</code>
          </div>
          <div
            style={{
              maxHeight: 210,
              overflowY: "auto",
              display: "flex",
              flexDirection: "column",
              gap: 4
            }}
          >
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
                  e.target.value = "";
                  if (!file) return;
                  try {
                    const parsed = JSON.parse(await file.text()) as PortalMappings;
                    if (!parsed || typeof parsed !== "object" || typeof parsed.pages !== "object" || parsed.pages === null) {
                      throw new Error("Invalid mappings file: expected a JSON object with a 'pages' map.");
                    }
                    const saved = await savePortalMappings(parsed);
                    onMappingsUpdated(saved);
                    setStatusIsError(false);
                    setStatusMsg("Imported portal mappings backup.");
                  } catch (err) {
                    setStatusIsError(true);
                    setStatusMsg(
                      err instanceof Error ? err.message : "Failed to import mappings JSON."
                    );
                  }
                }}
              />
            </label>
          </div>
        </div>
      )}
    </div>
  );
};
