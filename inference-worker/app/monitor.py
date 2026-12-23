"""Loopback-only, 100% offline /monitor web dashboard for the 4080 worker (Issue #47).

Security invariants:
- Every route rejects any non-loopback client IP, proxy forwarding header, or
  non-loopback Host header with 403 Forbidden (completely invisible to LAN).
- Strictly read-only: zero destructive/write/restart endpoints exposed.
- Zero external URLs, CDNs, or fonts in HTML/CSS/JS (passes test_zero_bleed.py).
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import math
import re
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response

from shared.version import APP_VERSION

from .config import WorkerSettings
from .page_logger import PAGE_CSV_COLUMNS

COLD_LOAD_THRESHOLD_MS = 400

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PAGES_FILE_RE = re.compile(r"^pages-(\d{4}-\d{2}-\d{2})\.(?:jsonl|csv)$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
_LOOPBACK_HOST_HEADERS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", ""})


def _extract_host_without_port(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[: end + 1] if end != -1 else raw
    return raw.split(":", 1)[0]


def require_loopback(request: Request) -> None:
    """Allow ONLY direct 127.0.0.1 / ::1 requests without proxy forwarding headers."""
    client_host = request.client.host if request.client else ""
    if client_host not in _LOOPBACK_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Monitor is restricted to localhost (127.0.0.1) only",
        )
    for hdr in ("x-forwarded-for", "forwarded", "x-real-ip"):
        if request.headers.get(hdr):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Proxied requests are not allowed on /monitor",
            )
    host_name = _extract_host_without_port(request.headers.get("host", ""))
    if host_name not in _LOOPBACK_HOST_HEADERS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Non-loopback Host header rejected on /monitor",
        )


def _local_today() -> date:
    return datetime.now().astimezone().date()


def _parse_date_or_today(raw: str | None) -> str:
    if not raw:
        return _local_today().isoformat()
    cleaned = raw.strip()
    if not _DATE_RE.fullmatch(cleaned):
        raise HTTPException(status_code=400, detail="Invalid date format (expected YYYY-MM-DD)")
    try:
        date.fromisoformat(cleaned)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid calendar date") from None
    return cleaned


def list_available_dates(log_dir: Path) -> list[str]:
    if not log_dir.exists():
        return []
    found: list[str] = []
    try:
        for path in log_dir.iterdir():
            if not path.is_file():
                continue
            m = _PAGES_FILE_RE.fullmatch(path.name)
            if m:
                found.append(m.group(1))
    except OSError:
        return []
    return sorted(set(found), reverse=True)


def read_jsonl_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        out.append(parsed)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return out


def read_csv_records(path: Path) -> list[dict[str, Any]]:
    """Fallback reader for WORKER_LOG_FORMAT=csv deployments."""
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if not row:
                    continue
                p2_raw = str(row.get("pass2_rereads") or "").strip()
                conf_raw = str(row.get("classification_confidence") or "").strip()
                try:
                    conf_val: float | None = float(conf_raw) if conf_raw else None
                except ValueError:
                    conf_val = None
                out.append(
                    {
                        "timestamp": row.get("timestamp", ""),
                        "endpoint": row.get("endpoint", ""),
                        "job_id": row.get("job_id", ""),
                        "status": row.get("status", ""),
                        "http_status": int(row.get("http_status") or 0),
                        "kind": row.get("kind", ""),
                        "kind_hint": row.get("kind_hint", ""),
                        "classification_confidence": conf_val,
                        "pass2_rereads": [x for x in p2_raw.split(";") if x] if p2_raw else [],
                        "duration_ms": int(row.get("duration_ms") or 0),
                        "slow_page": str(row.get("slow_page") or "").lower() == "true",
                        "ollama_calls": int(row.get("ollama_calls") or 0),
                        "ollama_load_ms": int(row.get("ollama_load_ms") or 0),
                        "ollama_eval_ms": int(row.get("ollama_eval_ms") or 0),
                        "prompt_tokens": int(row.get("prompt_tokens") or 0),
                        "eval_tokens": int(row.get("eval_tokens") or 0),
                        "json_parse_failed": (
                            str(row.get("json_parse_failed") or "").lower() == "true"
                        ),
                        "image_bytes": int(row.get("image_bytes") or 0),
                        "model": row.get("model", ""),
                        "error_type": row.get("error_type", ""),
                    }
                )
    except (OSError, ValueError):
        return []
    return out


def read_page_records(log_dir: Path, date_str: str) -> list[dict[str, Any]]:
    """Read page logs for a day, preferring JSONL and falling back to CSV."""
    jsonl_path = log_dir / f"pages-{date_str}.jsonl"
    if jsonl_path.is_file():
        return read_jsonl_records(jsonl_path)
    return read_csv_records(log_dir / f"pages-{date_str}.csv")


def compute_summary(
    log_dir: Path,
    *,
    days: int = 1,
    today: date | None = None,
) -> dict[str, Any]:
    clamped_days = max(1, min(90, int(days)))
    anchor = today or _local_today()
    date_strs = [(anchor - timedelta(days=offset)).isoformat() for offset in range(clamped_days)]

    records: list[dict[str, Any]] = []
    dates_with_data: list[str] = []
    for d_str in date_strs:
        day_rows = read_page_records(log_dir, d_str)
        if day_rows:
            dates_with_data.append(d_str)
            records.extend(day_rows)

    total = len(records)
    by_kind: dict[str, int] = {}
    unique_jobs: set[str] = set()
    durations: list[int] = []
    cold_loads = 0
    pass2_count = 0
    slow_count = 0
    parse_fail_count = 0
    error_count = 0

    for rec in records:
        kind = str(rec.get("kind") or "Unknown")
        by_kind[kind] = by_kind.get(kind, 0) + 1
        jid = str(rec.get("job_id") or "").strip()
        if jid:
            unique_jobs.add(jid)
        dur = int(rec.get("duration_ms") or 0)
        durations.append(dur)
        if int(rec.get("ollama_load_ms") or 0) >= COLD_LOAD_THRESHOLD_MS:
            cold_loads += 1
        p2 = rec.get("pass2_rereads")
        if isinstance(p2, list) and len(p2) > 0:
            pass2_count += 1
        if rec.get("slow_page"):
            slow_count += 1
        if rec.get("json_parse_failed"):
            parse_fail_count += 1
        if rec.get("status") != "ok":
            error_count += 1

    durations.sort()
    avg_ms = int(round(sum(durations) / total)) if total > 0 else 0
    if total > 0:
        idx = min(total - 1, max(0, math.ceil(0.95 * total) - 1))
        p95_ms = durations[idx]
    else:
        p95_ms = 0

    return {
        "days": clamped_days,
        "dates_covered": dates_with_data,
        "total_pages": total,
        "unique_jobs": len(unique_jobs),
        "by_kind": by_kind,
        "avg_duration_ms": avg_ms,
        "p95_duration_ms": p95_ms,
        "cold_load_count": cold_loads,
        "pass2_count": pass2_count,
        "pass2_rate": round(pass2_count / total, 4) if total > 0 else 0.0,
        "slow_count": slow_count,
        "parse_fail_count": parse_fail_count,
        "error_count": error_count,
    }


def _synthesize_csv_from_jsonl(jsonl_path: Path) -> str:
    rows = read_jsonl_records(jsonl_path)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(PAGE_CSV_COLUMNS)
    for rec in rows:
        p2 = rec.get("pass2_rereads")
        p2_str = ";".join(str(x) for x in p2) if isinstance(p2, list) else str(p2 or "")
        conf = rec.get("classification_confidence")
        writer.writerow(
            [
                rec.get("timestamp", ""),
                rec.get("endpoint", ""),
                rec.get("job_id", ""),
                rec.get("status", ""),
                rec.get("http_status", ""),
                rec.get("kind", ""),
                rec.get("kind_hint", ""),
                "" if conf is None else conf,
                p2_str,
                rec.get("duration_ms", 0),
                "true" if rec.get("slow_page") else "false",
                rec.get("ollama_calls", 0),
                rec.get("ollama_load_ms", 0),
                rec.get("ollama_eval_ms", 0),
                rec.get("prompt_tokens", 0),
                rec.get("eval_tokens", 0),
                "true" if rec.get("json_parse_failed") else "false",
                rec.get("image_bytes", 0),
                rec.get("model", ""),
                rec.get("error_type", ""),
            ]
        )
    return buf.getvalue()


MONITOR_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>JeffAutomation 4080 Server Monitor</title>
<style>
  :root {
    --bg: #0f172a; --surface: #1e293b; --surface-2: #0b1220; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #3b82f6;
    --ok: #22c55e; --warn: #f59e0b; --err: #ef4444; --purple: #a855f7;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 18px 22px; background: var(--bg); color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif; font-size: 13px;
  }
  header {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 12px; padding-bottom: 14px; border-bottom: 1px solid var(--border);
  }
  h1 { margin: 0; font-size: 18px; display: flex; align-items: center; gap: 10px; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px;
    border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid var(--border);
    background: var(--surface);
  }
  .pill.ok { color: #86efac; border-color: #166534; background: #052e16; }
  .pill.warn { color: #fde68a; border-color: #92400e; background: #451a03; }
  .pill.err { color: #fca5a5; border-color: #991b1b; background: #450a0a; }
  .pill.info { color: #bfdbfe; border-color: #1e40af; background: #172554; }
  .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  button, select, input {
    font-family: inherit; font-size: 12px; color: var(--text); background: var(--surface);
    border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px;
  }
  button { cursor: pointer; font-weight: 600; }
  button:hover { border-color: var(--accent); }
  button.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 10px; margin: 14px 0;
  }
  .card {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 8px; padding: 12px;
  }
  .card-label { font-size: 11px; color: var(--muted); text-transform: uppercase; }
  .card-val { font-size: 22px; font-weight: 700; margin-top: 4px; }
  .card-sub { font-size: 11px; color: var(--muted); margin-top: 3px; }
  .section-head {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 8px; margin: 16px 0 8px;
  }
  .section-head h2 { margin: 0; font-size: 14px; }
  .table-wrap {
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
    overflow-x: auto;
  }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { padding: 7px 10px; text-align: left; border-bottom: 1px solid var(--border); }
  th {
    color: var(--muted); font-size: 11px; text-transform: uppercase;
    background: var(--surface-2);
  }
  tr:last-child td { border-bottom: none; }
  .mono { font-family: Consolas, "Cascadia Code", monospace; font-size: 11px; }
  .badges { display: flex; flex-wrap: wrap; gap: 4px; }
  .tag {
    display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 10px; font-weight: 600;
  }
  .tag.slow { background: #78350f; color: #fde68a; }
  .tag.p2 { background: #3b0764; color: #e9d5ff; }
  .tag.cold { background: #1e3a8a; color: #bfdbfe; }
  .tag.err { background: #7f1d1d; color: #fecaca; }
  .tag.ok { background: #14532d; color: #bbf7d0; }
  .log-bar {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 8px; margin-top: 10px; padding: 8px 12px; background: var(--surface-2);
    border: 1px solid var(--border); border-radius: 8px; font-size: 12px;
  }
  .muted { color: var(--muted); }
</style>
</head>
<body>
<header>
  <h1>
    JeffAutomation 4080 Server Monitor
    <span id="pill-status" class="pill">Checking...</span>
    <span id="pill-vram" class="pill">VRAM: --</span>
    <span id="pill-inflight" class="pill info">0 active</span>
  </h1>
  <div class="controls">
    <button id="btn-d1" class="active" onclick="setDays(1)">Today</button>
    <button id="btn-d7" onclick="setDays(7)">7 Days</button>
    <button id="btn-d30" onclick="setDays(30)">30 Days</button>
    <label class="muted"><input type="checkbox" id="chk-auto" checked /> Auto-refresh</label>
    <button onclick="refreshAll()">Refresh</button>
  </div>
</header>

<div class="log-bar">
  <div>
    <span class="muted">Model:</span> <strong id="meta-model">--</strong>
    &nbsp;|&nbsp; <span class="muted">Uptime:</span> <strong id="meta-uptime">--</strong>
    &nbsp;|&nbsp; <span class="muted">Logs:</span> <span id="meta-logdir" class="mono">--</span>
  </div>
  <div class="controls">
    <button onclick="copyLogDir()">Copy Log Path</button>
    <button onclick="downloadCsv()">Download CSV</button>
  </div>
</div>

<div class="grid">
  <div class="card">
    <div class="card-label">Pages Processed</div>
    <div class="card-val" id="stat-pages">0</div>
    <div class="card-sub" id="stat-jobs">0 grouped jobs</div>
  </div>
  <div class="card">
    <div class="card-label">Avg / P95 Latency</div>
    <div class="card-val" id="stat-lat">--</div>
    <div class="card-sub" id="stat-cold">0 cold VRAM loads</div>
  </div>
  <div class="card">
    <div class="card-label">Pass-2 Re-Reads</div>
    <div class="card-val" id="stat-p2">0%</div>
    <div class="card-sub" id="stat-p2-sub">0 pages</div>
  </div>
  <div class="card">
    <div class="card-label">Anomalies &amp; Errors</div>
    <div class="card-val" id="stat-err">0</div>
    <div class="card-sub" id="stat-anom">0 slow, 0 parse fails</div>
  </div>
  <div class="card">
    <div class="card-label">By Document Kind</div>
    <div class="card-sub" id="stat-kinds" style="margin-top:6px;line-height:1.5;">No data</div>
  </div>
</div>

<div class="section-head">
  <h2>Recent Pages</h2>
  <div class="controls">
    <input type="date" id="flt-date" onchange="refreshPagesAndEvents()" />
    <select id="flt-kind" onchange="refreshPagesAndEvents()">
      <option value="">All Kinds</option>
      <option value="TR-13A_P1">TR-13A_P1</option>
      <option value="TR-13A_P2">TR-13A_P2</option>
      <option value="TR-13A_P3">TR-13A_P3</option>
      <option value="TR-13B">TR-13B</option>
      <option value="Receipt">Receipt</option>
      <option value="Vehicle_Title">Vehicle_Title</option>
      <option value="Unknown">Unknown</option>
    </select>
    <select id="flt-status" onchange="refreshPagesAndEvents()">
      <option value="">All Status</option>
      <option value="ok">OK</option>
      <option value="error">Error</option>
    </select>
    <input
      type="text" id="flt-job" placeholder="Filter job_id..."
      oninput="debouncedRefreshPages()" style="width:130px"
    />
  </div>
</div>
<div class="table-wrap">
  <table>
    <thead>
      <tr>
        <th>Time</th><th>Kind</th><th>Model</th><th>Hint</th><th>Job</th><th>Total</th>
        <th>Ollama (Load / Eval)</th><th>Pass-2 &amp; Flags</th><th>Status</th>
      </tr>
    </thead>
    <tbody id="tbody-pages"><tr><td colspan="9" class="muted">Loading...</td></tr></tbody>
  </table>
</div>

<div class="section-head">
  <h2>Server Events</h2>
</div>
<div class="table-wrap">
  <table>
    <thead><tr><th>Time</th><th>Event</th><th>Details</th></tr></thead>
    <tbody id="tbody-events"><tr><td colspan="3" class="muted">Loading...</td></tr></tbody>
  </table>
</div>

<script>
const COLD_LOAD_THRESHOLD_MS = 400;
let selectedDays = 1;
let currentLogDir = "";
let isRefreshing = false;
let pagesSeq = 0;
let jobFilterTimer = null;
let lastKnownToday = "";

function todayLocalIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function fmtMs(ms) {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${ms}ms`;
}

function fmtUptime(sec) {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function setDays(d) {
  selectedDays = d;
  [1, 7, 30].forEach(n => {
    document.getElementById("btn-d" + n).classList.toggle("active", n === d);
  });
  refreshSummary();
}

async function refreshStatus() {
  const pSt = document.getElementById("pill-status");
  try {
    const r = await fetch("/monitor/api/status");
    if (!r.ok) {
      pSt.textContent = "Worker Offline";
      pSt.className = "pill err";
      return;
    }
    const st = await r.json();
    currentLogDir = st.log_dir || "";
    const fastM = st.model || "--";
    const tr13bM = st.tr13b_model || fastM;
    const modelLabel = tr13bM && tr13bM !== fastM
      ? `Fast: ${fastM} | TR-13B: ${tr13bM}`
      : fastM;
    document.getElementById("meta-model").textContent =
      `${modelLabel} (keep_alive ${st.keep_alive})`;
    document.getElementById("meta-uptime").textContent = fmtUptime(st.uptime_seconds || 0);
    document.getElementById("meta-logdir").textContent = currentLogDir || "(disabled)";

    pSt.textContent = st.ollama_reachable ? `Online v${st.version}` : "Ollama Unreachable";
    pSt.className = "pill " + (st.ollama_reachable ? "ok" : "err");

    const pInf = document.getElementById("pill-inflight");
    const inf = st.in_flight_pages || 0;
    pInf.textContent = inf > 0 ? `${inf} extracting...` : "0 active";
    pInf.className = "pill " + (inf > 0 ? "warn" : "info");

    const pVram = document.getElementById("pill-vram");
    const v = st.vram || {};
    if (!v.reachable) {
      pVram.textContent = "VRAM: Unknown";
      pVram.className = "pill err";
    } else if (v.loaded && v.models && v.models.length) {
      const totalMb = v.models.reduce((sum, m) => sum + (Number(m.size_vram_mb) || 0), 0);
      const summary = v.models.length > 1
        ? `VRAM Loaded (${v.models.length} models, ${totalMb.toFixed(0)} MB)`
        : `VRAM Loaded (${v.models[0].size_vram_mb} MB)`;
      pVram.textContent = summary;
      pVram.title = v.models.map(m => `${m.name}: ${m.size_vram_mb} MB`).join(" | ");
      pVram.className = "pill warn";
    } else {
      pVram.textContent = "VRAM Idle (Unloaded)";
      pVram.className = "pill ok";
    }
  } catch {
    pSt.textContent = "Worker Offline";
    pSt.className = "pill err";
  }
}

async function refreshSummary() {
  const r = await fetch(`/monitor/api/summary?days=${selectedDays}`);
  if (!r.ok) return;
  const s = await r.json();
  document.getElementById("stat-pages").textContent = s.total_pages;
  document.getElementById("stat-jobs").textContent = `${s.unique_jobs} grouped job(s)`;
  document.getElementById("stat-lat").textContent = s.total_pages
    ? `${fmtMs(s.avg_duration_ms)} / ${fmtMs(s.p95_duration_ms)}`
    : "--";
  document.getElementById("stat-cold").textContent = `${s.cold_load_count} cold VRAM load(s)`;
  document.getElementById("stat-p2").textContent = `${Math.round((s.pass2_rate || 0) * 100)}%`;
  document.getElementById("stat-p2-sub").textContent = `${s.pass2_count} page(s)`;
  document.getElementById("stat-err").textContent = s.error_count;
  document.getElementById("stat-anom").textContent =
    `${s.slow_count} slow, ${s.parse_fail_count} parse fail(s)`;

  const kinds = Object.entries(s.by_kind || {});
  document.getElementById("stat-kinds").innerHTML = kinds.length
    ? kinds.map(([k, v]) => `<strong>${esc(k)}</strong>: ${v}`).join(" &middot; ")
    : "No pages logged in window";
}

function debouncedRefreshPages() {
  if (jobFilterTimer !== null) clearTimeout(jobFilterTimer);
  jobFilterTimer = setTimeout(() => {
    jobFilterTimer = null;
    refreshPagesAndEvents();
  }, 220);
}

async function refreshPagesAndEvents() {
  const seq = ++pagesSeq;
  const d = document.getElementById("flt-date").value || todayLocalIso();
  const kind = document.getElementById("flt-kind").value;
  const st = document.getElementById("flt-status").value;
  const job = document.getElementById("flt-job").value.trim();

  const q = new URLSearchParams({ date: d, limit: "200" });
  if (kind) q.set("kind", kind);
  if (st) q.set("status", st);
  if (job) q.set("job_id", job);

  let rp, re;
  try {
    [rp, re] = await Promise.all([
      fetch(`/monitor/api/pages?${q.toString()}`),
      fetch(`/monitor/api/events?date=${encodeURIComponent(d)}&limit=100`)
    ]);
  } catch {
    return;
  }
  if (seq !== pagesSeq) return;

  if (rp.ok) {
    const data = await rp.json();
    if (seq !== pagesSeq) return;
    const tb = document.getElementById("tbody-pages");
    if (!data.pages || !data.pages.length) {
      tb.innerHTML = '<tr><td colspan="9" class="muted">No matching pages for this date.</td></tr>';
    } else {
      tb.innerHTML = data.pages.map(p => {
        const flags = [];
        if (p.slow_page) flags.push('<span class="tag slow">SLOW</span>');
        if (p.json_parse_failed) flags.push('<span class="tag err">PARSE FAIL</span>');
        if ((p.ollama_load_ms || 0) >= COLD_LOAD_THRESHOLD_MS) {
          flags.push('<span class="tag cold">COLD LOAD</span>');
        }
        (p.pass2_rereads || []).forEach(f => {
          flags.push(`<span class="tag p2">P2:${esc(f)}</span>`);
        });
        const t = String(p.timestamp || "").slice(11, 19);
        const stTag = p.status === "ok"
          ? `<span class="tag ok">OK ${p.http_status}</span>`
          : `<span class="tag err">${esc(p.error_type || "ERR")} ${p.http_status}</span>`;
        const olSummary = `${fmtMs(p.ollama_load_ms || 0)} / `
          + `${fmtMs(p.ollama_eval_ms || 0)} (${p.ollama_calls || 0}x)`;
        return `<tr>
          <td class="mono">${esc(t)}</td>
          <td><strong>${esc(p.kind || "--")}</strong></td>
          <td class="mono muted">${esc(p.model || "--")}</td>
          <td class="muted">${esc(p.kind_hint || "VLM")}</td>
          <td class="mono muted">${esc(p.job_id || "--")}</td>
          <td class="mono">${fmtMs(p.duration_ms || 0)}</td>
          <td class="mono muted">${olSummary}</td>
          <td><div class="badges">${flags.join("")}</div></td>
          <td>${stTag}</td>
        </tr>`;
      }).join("");
    }
  }

  if (re.ok) {
    const ev = await re.json();
    const tb = document.getElementById("tbody-events");
    if (!ev.events || !ev.events.length) {
      tb.innerHTML = '<tr><td colspan="3" class="muted">No server events for this date.</td></tr>';
    } else {
      tb.innerHTML = ev.events.map(e => {
        const t = String(e.timestamp || "").slice(11, 19);
        const details = Object.entries(e)
          .filter(([k]) => k !== "timestamp" && k !== "event")
          .map(([k, v]) => `${esc(k)}=${esc(v)}`)
          .join(", ");
        return `<tr>
          <td class="mono">${esc(t)}</td>
          <td><strong>${esc(e.event)}</strong></td>
          <td class="mono muted">${details || "--"}</td>
        </tr>`;
      }).join("");
    }
  }
}

async function refreshAll() {
  if (isRefreshing) return;
  isRefreshing = true;
  try {
    const nowToday = todayLocalIso();
    const dateInput = document.getElementById("flt-date");
    if (lastKnownToday && dateInput.value === lastKnownToday && nowToday !== lastKnownToday) {
      dateInput.value = nowToday;
    }
    lastKnownToday = nowToday;
    await Promise.all([refreshStatus(), refreshSummary(), refreshPagesAndEvents()]);
  } finally {
    isRefreshing = false;
  }
}

function copyLogDir() {
  if (!currentLogDir) return;
  navigator.clipboard?.writeText(currentLogDir).catch(() => {});
}

function downloadCsv() {
  const d = document.getElementById("flt-date").value || todayLocalIso();
  window.location.href = `/monitor/api/export.csv?date=${encodeURIComponent(d)}`;
}

lastKnownToday = todayLocalIso();
document.getElementById("flt-date").value = lastKnownToday;
refreshAll();
setInterval(() => {
  if (document.getElementById("chk-auto").checked && document.visibilityState === "visible") {
    refreshAll();
  }
}, 4000);
</script>
</body>
</html>
"""


def build_monitor_router(
    *,
    settings: WorkerSettings,
    started_monotonic: float,
    get_in_flight: Callable[[], int],
    check_ollama_health: Callable[[], Awaitable[bool]],
    get_vram_status: Callable[[], Awaitable[dict[str, Any]]],
) -> APIRouter:
    """Create the loopback-only read-only /monitor router."""
    router = APIRouter(prefix="/monitor", dependencies=[Depends(require_loopback)])

    @router.get("", response_class=HTMLResponse)
    @router.get("/", response_class=HTMLResponse)
    async def monitor_page() -> HTMLResponse:
        return HTMLResponse(content=MONITOR_HTML)

    @router.get("/api/status")
    async def monitor_status() -> dict[str, Any]:
        ollama_ok, vram = await asyncio.gather(check_ollama_health(), get_vram_status())
        return {
            "version": APP_VERSION,
            "uptime_seconds": round(max(0.0, time.monotonic() - started_monotonic), 1),
            "model": settings.ollama_vision_model,
            "tr13b_model": settings.ollama_tr13b_model,
            "keep_alive": settings.ollama_keep_alive,
            "page_logging_enabled": settings.page_log_enabled,
            "log_dir": str(settings.page_log_dir),
            "retention_days": settings.page_log_retention_days,
            "in_flight_pages": get_in_flight(),
            "ollama_reachable": ollama_ok,
            "vram": vram,
        }

    @router.get("/api/summary")
    def monitor_summary(days: int = Query(default=1, ge=1, le=90)) -> dict[str, Any]:
        return compute_summary(settings.page_log_dir, days=days)

    @router.get("/api/pages")
    def monitor_pages(
        date_str: str | None = Query(default=None, alias="date"),
        kind: str = Query(default=""),
        page_status: str = Query(default="", alias="status"),
        job_id: str = Query(default=""),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> dict[str, Any]:
        target_date = _parse_date_or_today(date_str)
        rows = read_page_records(settings.page_log_dir, target_date)
        if kind:
            rows = [r for r in rows if r.get("kind") == kind]
        if page_status:
            rows = [r for r in rows if r.get("status") == page_status]
        if job_id:
            q = job_id.strip().lower()
            rows = [r for r in rows if q in str(r.get("job_id") or "").lower()]
        rows.reverse()
        return {
            "date": target_date,
            "available_dates": list_available_dates(settings.page_log_dir),
            "total": len(rows),
            "pages": rows[:limit],
        }

    @router.get("/api/events")
    def monitor_events(
        date_str: str | None = Query(default=None, alias="date"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        target_date = _parse_date_or_today(date_str)
        events = read_jsonl_records(settings.page_log_dir / f"server-{target_date}.jsonl")
        events.reverse()
        return {
            "date": target_date,
            "total": len(events),
            "events": events[:limit],
        }

    @router.get("/api/export.csv")
    def monitor_export_csv(
        date_str: str | None = Query(default=None, alias="date"),
    ) -> Response:
        target_date = _parse_date_or_today(date_str)
        csv_path = settings.page_log_dir / f"pages-{target_date}.csv"
        jsonl_path = settings.page_log_dir / f"pages-{target_date}.jsonl"
        content = ""
        if csv_path.is_file():
            try:
                content = csv_path.read_text(encoding="utf-8-sig")
            except OSError:
                content = _synthesize_csv_from_jsonl(jsonl_path)
        else:
            content = _synthesize_csv_from_jsonl(jsonl_path)
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="pages-{target_date}.csv"',
            },
        )

    return router
