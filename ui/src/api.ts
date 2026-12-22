import type {
  HubConfig,
  HubStateSnapshot,
  InspectionCase,
  OfficerProfile,
  PortalMappings,
  QueuedExtractionJob,
  UpdateStatus
} from "./types";

const DEFAULT_HUB_ORIGIN = "http://127.0.0.1:47821";

export function detectUiMode(): "desktop" | "sidepanel" {
  const params = new URLSearchParams(window.location.search);
  const explicit = params.get("mode");
  if (explicit === "sidepanel" || explicit === "desktop") {
    return explicit;
  }
  if (window.location.protocol === "chrome-extension:" || window.location.protocol === "extension:") {
    return "sidepanel";
  }
  return window.innerWidth <= 520 ? "sidepanel" : "desktop";
}

export function getHubOrigin(): string {
  if (
    window.location.protocol === "http:" &&
    (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") &&
    window.location.port === "47821"
  ) {
    return window.location.origin;
  }
  return DEFAULT_HUB_ORIGIN;
}

export function assetUrl(relativeOrApiPath: string): string {
  if (!relativeOrApiPath) return "";
  if (relativeOrApiPath.startsWith("http://127.0.0.1")) return relativeOrApiPath;
  return `${getHubOrigin()}${relativeOrApiPath}`;
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers ?? {});
  headers.set("X-Jeff-Client", "1");
  const res = await fetch(`${getHubOrigin()}${path}`, { ...init, headers });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`Hub API ${res.status}: ${detail}`);
  }
  return (await res.json()) as T;
}

export async function fetchHubState(): Promise<HubStateSnapshot> {
  return apiJson<HubStateSnapshot>("/api/state");
}

export async function fetchUpdateStatus(): Promise<UpdateStatus> {
  return apiJson<UpdateStatus>("/api/updates/status");
}

export async function checkForUpdates(): Promise<UpdateStatus> {
  return apiJson<UpdateStatus>("/api/updates/check", { method: "POST" });
}

export async function applyUpdate(): Promise<UpdateStatus> {
  return apiJson<UpdateStatus>("/api/updates/apply", { method: "POST" });
}

export async function ackUpdateNotice(): Promise<UpdateStatus> {
  return apiJson<UpdateStatus>("/api/updates/ack-notice", { method: "POST" });
}

export async function wakeServer(): Promise<{
  ok: boolean;
  gpu_status: string;
  sent_wol: boolean;
  message: string;
}> {
  return apiJson("/api/worker/wake", { method: "POST" });
}

export async function uploadSingleCase(files: File[]): Promise<InspectionCase> {
  const fd = new FormData();
  for (const f of files) {
    fd.append("files", f, f.name);
  }
  return apiJson<InspectionCase>("/api/cases/upload", { method: "POST", body: fd });
}

export async function uploadBulkBatch(files: File[]): Promise<{
  cases: InspectionCase[];
  unassigned_receipts: unknown[];
  manual_fallback: boolean;
}> {
  const fd = new FormData();
  for (const f of files) {
    fd.append("files", f, f.name);
  }
  return apiJson("/api/batch/upload", { method: "POST", body: fd });
}

export async function enqueueSingleCase(files: File[]): Promise<{
  job: QueuedExtractionJob;
  extraction_queue: QueuedExtractionJob[];
}> {
  const fd = new FormData();
  for (const f of files) {
    fd.append("files", f, f.name);
  }
  return apiJson("/api/cases/enqueue", { method: "POST", body: fd });
}

export async function enqueueBulkBatch(files: File[]): Promise<{
  job: QueuedExtractionJob;
  extraction_queue: QueuedExtractionJob[];
}> {
  const fd = new FormData();
  for (const f of files) {
    fd.append("files", f, f.name);
  }
  return apiJson("/api/batch/enqueue", { method: "POST", body: fd });
}

export async function cancelQueuedExtraction(jobId: string): Promise<{
  cancelled: string;
  extraction_queue: QueuedExtractionJob[];
}> {
  return apiJson(`/api/extraction-queue/${encodeURIComponent(jobId)}`, { method: "DELETE" });
}

export async function selectCase(caseId: string): Promise<void> {
  await apiJson(`/api/cases/${encodeURIComponent(caseId)}/select`, { method: "POST" });
}

export async function patchCase(
  caseId: string,
  patch: Record<string, unknown>
): Promise<InspectionCase> {
  return apiJson<InspectionCase>(`/api/cases/${encodeURIComponent(caseId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch)
  });
}

export async function fetchPortalPayload(
  caseId: string,
  stage?: "stage_a" | "stage_b"
): Promise<{
  case_id: string;
  stage: "stage_a" | "stage_b";
  available_stages?: ("stage_a" | "stage_b")[];
  flags: { field: string; severity: string; message: string; resolved: boolean }[];
  date_formats?: Record<string, string>;
  pages: Record<string, Record<string, unknown>>;
}> {
  const query = stage ? `?stage=${encodeURIComponent(stage)}` : "";
  return apiJson(`/api/cases/${encodeURIComponent(caseId)}/portal-payload${query}`);
}

export async function mergeCases(
  targetCaseId: string,
  sourceCaseId: string
): Promise<InspectionCase> {
  return apiJson<InspectionCase>(`/api/cases/${encodeURIComponent(targetCaseId)}/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_case_id: sourceCaseId })
  });
}

export async function assignReceipt(caseId: string, receiptId: string): Promise<InspectionCase> {
  return apiJson<InspectionCase>(`/api/cases/${encodeURIComponent(caseId)}/assign-receipt`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ receipt_id: receiptId })
  });
}

export async function wipeCase(caseId: string): Promise<void> {
  await apiJson(`/api/cases/${encodeURIComponent(caseId)}`, { method: "DELETE" });
}

export async function purgeSession(): Promise<void> {
  await apiJson("/api/session/purge", { method: "POST" });
}

export async function saveOfficerProfile(profile: OfficerProfile): Promise<OfficerProfile> {
  return apiJson<OfficerProfile>("/api/config/officer-profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(profile)
  });
}

export async function saveHubConfig(config: HubConfig): Promise<HubConfig> {
  return apiJson<HubConfig>("/api/config/hub", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(config)
  });
}

export async function savePortalMappings(mappings: PortalMappings): Promise<PortalMappings> {
  return apiJson<PortalMappings>("/api/config/portal-mappings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(mappings)
  });
}

interface PywebviewWindowApi {
  get_state?: () => Promise<{ desktop_controls: boolean; maximized: boolean }>;
  minimize?: () => Promise<boolean>;
  toggle_maximize?: () => Promise<{ ok?: boolean; maximized: boolean }>;
  close?: () => Promise<boolean>;
  start_drag?: () => Promise<boolean>;
  start_resize?: (edge: string) => Promise<boolean>;
}

function getNativeWindowApi(): PywebviewWindowApi | undefined {
  return (window as unknown as { pywebview?: { api?: PywebviewWindowApi } }).pywebview?.api;
}

export async function fetchWindowState(): Promise<{
  desktop_controls: boolean;
  maximized: boolean;
}> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.get_state) {
    try {
      return await nativeApi.get_state();
    } catch {
      // Fall back to HTTP below
    }
  }
  return apiJson("/api/window/state");
}

export async function minimizeDesktopWindow(): Promise<void> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.minimize) {
    try {
      await nativeApi.minimize();
      return;
    } catch {
      // Fall back to HTTP below
    }
  }
  await apiJson("/api/window/minimize", { method: "POST" });
}

export async function toggleMaximizeDesktopWindow(): Promise<{ maximized: boolean }> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.toggle_maximize) {
    try {
      const res = await nativeApi.toggle_maximize();
      return { maximized: Boolean(res?.maximized) };
    } catch {
      // Fall back to HTTP below
    }
  }
  return apiJson("/api/window/toggle-maximize", { method: "POST" });
}

export async function closeDesktopWindow(): Promise<void> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.close) {
    try {
      await nativeApi.close();
      return;
    } catch {
      // Fall back to HTTP below
    }
  }
  await apiJson("/api/window/close", { method: "POST" });
}

export async function startDesktopWindowDrag(): Promise<void> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.start_drag) {
    try {
      await nativeApi.start_drag();
      return;
    } catch {
      // Fall back to HTTP below
    }
  }
  await fetch(`${getHubOrigin()}/api/window/start-drag`, {
    method: "POST",
    headers: { "X-Jeff-Client": "1" }
  }).catch(() => {});
}

export async function startDesktopWindowResize(edge: string): Promise<void> {
  const nativeApi = getNativeWindowApi();
  if (nativeApi?.start_resize) {
    try {
      await nativeApi.start_resize(edge);
      return;
    } catch {
      // Fall back to HTTP below
    }
  }
  await fetch(`${getHubOrigin()}/api/window/start-resize?edge=${encodeURIComponent(edge)}`, {
    method: "POST",
    headers: { "X-Jeff-Client": "1" }
  }).catch(() => {});
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall back to execCommand below
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

export function connectHubWebSocket(
  onMessage: (event: { type: string; payload: Record<string, unknown> }) => void,
  onStatusChange: (connected: boolean) => void
): () => void {
  let ws: WebSocket | null = null;
  let closedByCaller = false;
  let retryTimer: number | null = null;

  const connect = () => {
    if (closedByCaller) return;
    const wsUrl = `${getHubOrigin().replace(/^http/, "ws")}/ws`;
    ws = new WebSocket(wsUrl);
    ws.onopen = () => onStatusChange(true);
    ws.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(String(ev.data)) as {
          type: string;
          payload: Record<string, unknown>;
        };
        onMessage(parsed);
      } catch {
        // Ignore malformed messages
      }
    };
    ws.onclose = () => {
      onStatusChange(false);
      if (!closedByCaller) {
        retryTimer = window.setTimeout(connect, 2000);
      }
    };
    ws.onerror = () => {
      ws?.close();
    };
  };

  connect();
  return () => {
    closedByCaller = true;
    if (retryTimer !== null) window.clearTimeout(retryTimer);
    ws?.close();
  };
}
